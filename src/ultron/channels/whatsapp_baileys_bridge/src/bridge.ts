/**
 * Ultron WhatsApp Baileys Bridge
 *
 * JSON-line protocol on stdio:
 *
 * Input commands (stdin):
 *   {"type":"send","jid":"<jid>","text":"<message>"}
 *   {"type":"call.accept","call_id":"<id>"}
 *   {"type":"call.reject","call_id":"<id>","reason":"declined"}
 *   {"type":"call.end","call_id":"<id>","reason":"completed"}
 *   {"type":"call.say","call_id":"<id>","wav_b64":"<wav>","speak_ms":1200,"then_end":false}
 *   {"type":"call.dial","request_id":"<id>","phone":"<digits>","duration_ms":300000}
 *   {"type":"disconnect"}
 *
 * Output events (stdout):
 *   {"type":"message","jid":"<jid>","sender":"<sender>","text":"<text>","message_id":"<id>"}
 *   {"type":"call","action":"incoming|dialed|accepted|connected|audio_ready|streaming|ended|rejected|error",...}
 *   {"type":"call.audio","call_id":"<id>","adapter":"whatsapp","pcm":"<base64 f32le 16kHz mono>"}
 *   {"type":"status","status":"connected"|"disconnected"}
 *   {"type":"qr","data":"<qr-string>"}
 *   {"type":"error","message":"<description>"}
 */

import makeWASocket, {
  DisconnectReason,
  useMultiFileAuthState,
} from "@innovatorssoft/baileys";
import * as readline from "readline";
import * as qrcodeTerminal from "qrcode-terminal";
import pino from "pino";
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import { spawnSync } from "child_process";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function emit(event: Record<string, unknown>): void {
  process.stdout.write(JSON.stringify(event) + "\n");
}

function parseArgs(): { authDir: string } {
  const args = process.argv.slice(2);
  let authDir = "./auth";
  for (let i = 0; i < args.length; i++) {
    if (args[i] === "--auth-dir" && i + 1 < args.length) {
      authDir = args[i + 1];
      break;
    }
  }
  return { authDir };
}

const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), "ultron-wa-call-"));
let speechSeq = 0;

interface CallRecord {
  session: any;
  direction: "incoming" | "outgoing";
  ended: boolean;
  files: string[];
}

const callSessions = new Map<string, CallRecord>();
const pendingAudio = new Map<string, string>();
const pendingEnd = new Map<string, number>();

function makePaddedWav(wavB64: string): string | null {
  if (!wavB64) return null;
  const raw = Buffer.from(wavB64, "base64");
  if (!raw.length) return null;
  speechSeq += 1;
  const input = path.join(tmpRoot, `in-${speechSeq}.wav`);
  const output = path.join(tmpRoot, `out-${speechSeq}.wav`);
  fs.writeFileSync(input, raw);
  const proc = spawnSync(
    "ffmpeg",
    [
      "-y",
      "-hide_banner",
      "-loglevel",
      "error",
      "-i",
      input,
      "-af",
      "apad=pad_dur=30",
      "-ar",
      "16000",
      "-ac",
      "1",
      "-c:a",
      "pcm_s16le",
      output,
    ],
    { encoding: "utf8", timeout: 20000 },
  );
  if (proc.status === 0 && fs.existsSync(output)) {
    try {
      fs.unlinkSync(input);
    } catch {}
    return output;
  }
  logger("warn", `ffmpeg speech prep failed: ${proc.stderr || "unknown error"}`);
  return input;
}

function logger(level: string, message: string): void {
  if (level === "error" || level === "warn") {
    process.stderr.write(`[wa-bridge] ${message}\n`);
  }
}

function playAudio(callId: string, filePath: string): void {
  const rec = callSessions.get(callId);
  if (!rec || rec.ended || rec.session?.ended) return;
  const s = rec.session;
  if (!s || !s._captureReady || !s._capturePtr || !s.engine) {
    pendingAudio.set(callId, filePath);
    return;
  }
  try {
    s.stopAudio?.();
  } catch {}
  try {
    s._audioSource = filePath;
    s._durationMs = 0;
    s._repeatAudio = false;
    s.startAudio(
      s._captureSampleRate || 16000,
      s._captureChannels || 1,
      s._captureFramesPerChunk || 320,
      (chunk: Float32Array) => {
        if (!rec || rec.ended || s.ended) return;
        if (s.engine && s._capturePtr) {
          s.engine.sendAudioData(chunk, s._capturePtr);
        }
      },
    );
    // The upstream feeder ends the call when a non-silence file finishes.
    // The padded file never finishes during a normal turn, and this also
    // keeps that onEnd callback from hanging up between turns.
    s._audioSource = "silence";
  } catch (err: any) {
    emit({
      type: "call",
      action: "error",
      adapter: "whatsapp",
      call_id: callId,
      message: `Audio playback failed: ${err?.message || err}`,
    });
  }
}

function scheduleEnd(callId: string, delayMs: number): void {
  if (!delayMs || delayMs <= 0) return;
  setTimeout(() => {
    const rec = callSessions.get(callId);
    if (rec && !rec.ended) {
      void rec.session?.end?.("completed")?.catch?.(() => {});
    }
  }, delayMs);
  pendingEnd.delete(callId);
}

function maybePlayPending(callId: string): void {
  const filePath = pendingAudio.get(callId);
  if (!filePath) return;
  pendingAudio.delete(callId);
  playAudio(callId, filePath);
  const delay = pendingEnd.get(callId);
  if (delay) {
    pendingEnd.delete(callId);
    scheduleEnd(callId, delay);
  }
}

function attachCall(
  session: any,
  direction: "incoming" | "outgoing",
  extra: Record<string, unknown> = {},
): CallRecord {
  const callId = String(session.callId || "");
  const existing = callSessions.get(callId);
  if (existing && !existing.ended) return existing;

  const rec: CallRecord = { session, direction, ended: false, files: [] };
  callSessions.set(callId, rec);

  emit({
    type: "call",
    action: direction === "incoming" ? "incoming" : "dialed",
    adapter: "whatsapp",
    call_id: callId,
    from: session.peerJid || session.callCreator || "",
    peer_jid: session.peerJid || "",
    caller_pn: session.callerPn || "",
    is_video: Boolean(session.isVideo),
    direction,
    ...extra,
  });

  session.on("accepted", () => {
    emit({ type: "call", action: "accepted", adapter: "whatsapp", call_id: callId });
  });
  session.on("connected", () => {
    emit({ type: "call", action: "connected", adapter: "whatsapp", call_id: callId });
  });
  session.on("audioReady", () => {
    emit({ type: "call", action: "audio_ready", adapter: "whatsapp", call_id: callId });
    maybePlayPending(callId);
  });
  session.on("streaming", () => {
    emit({ type: "call", action: "streaming", adapter: "whatsapp", call_id: callId });
  });
  session.on("audio", (pcm: any) => {
    try {
      if (!pcm) return;
      let bytes: Buffer;
      if (pcm instanceof Float32Array) {
        bytes = Buffer.from(pcm.buffer, pcm.byteOffset, pcm.byteLength);
      } else if (Buffer.isBuffer(pcm)) {
        bytes = pcm;
      } else if (pcm.buffer instanceof ArrayBuffer) {
        bytes = Buffer.from(pcm.buffer, pcm.byteOffset || 0, pcm.byteLength || pcm.buffer.byteLength);
      } else {
        return;
      }
      emit({
        type: "call.audio",
        adapter: "whatsapp",
        call_id: callId,
        pcm: bytes.toString("base64"),
      });
    } catch {}
  });
  session.on("ended", (reason: any) => {
    if (rec.ended) return;
    rec.ended = true;
    pendingAudio.delete(callId);
    pendingEnd.delete(callId);
    const endedReason = String(reason || "ended");
    emit({
      type: "call",
      action: endedReason === "rejected" ? "rejected" : "ended",
      adapter: "whatsapp",
      call_id: callId,
      reason: endedReason,
    });
    for (const file of rec.files) {
      try {
        fs.unlinkSync(file);
      } catch {}
    }
    callSessions.delete(callId);
  });
  session.on("error", (err: any) => {
    emit({
      type: "call",
      action: "error",
      adapter: "whatsapp",
      call_id: callId,
      message: String(err?.message || err || "call error"),
    });
  });

  return rec;
}

// ---------------------------------------------------------------------------
// Main
// ---------------------------------------------------------------------------

async function main(): Promise<void> {
  const { authDir } = parseArgs();

  const { state, saveCreds } = await useMultiFileAuthState(authDir);
  const silentLogger = pino({ level: "silent" });

  let sock: any = null;

  function startSocket(): void {
    sock = makeWASocket({
      auth: state,
      printQRInTerminal: false,
      logger: silentLogger,
    });

    sock.ev.on("creds.update", saveCreds);

    sock.ev.on("connection.update", (update: any) => {
      const { connection, lastDisconnect, qr } = update;

      if (qr) {
        // Show QR in stderr for local debugging and emit structured event.
        qrcodeTerminal.generate(qr, { small: true }, (code: string) => {
          process.stderr.write(code + "\n");
        });
        emit({ type: "qr", data: qr });
      }

      if (connection === "close") {
        // Baileys has no DisconnectReason.unknown; a missing code means a
        // transient failure and falls through to the reconnect branch.
        const statusCode: number | undefined = (lastDisconnect?.error as any)
          ?.output?.statusCode;

        if (statusCode === DisconnectReason.loggedOut) {
          emit({ type: "status", status: "disconnected" });
          emit({ type: "error", message: "Logged out from WhatsApp" });
        } else {
          // Attempt reconnect for transient failures.
          emit({ type: "status", status: "disconnected" });
          startSocket();
        }
      } else if (connection === "open") {
        emit({ type: "status", status: "connected" });
      }
    });

    sock.ev.on("messages.upsert", (m: any) => {
      for (const msg of m.messages) {
        if (!msg.message || msg.key.fromMe) continue;
        const text =
          msg.message.conversation ||
          msg.message.extendedTextMessage?.text ||
          "";
        if (!text) continue;

        emit({
          type: "message",
          jid: msg.key.remoteJid || "",
          sender: msg.key.participant || msg.key.remoteJid || "",
          text,
          message_id: msg.key.id || "",
        });
      }
    });

    // Incoming WhatsApp voice/video call offers. The local Python call
    // assistant decides whether to accept, reject or leave the call ringing.
    sock.ev.on("call.incoming", (session: any) => {
      attachCall(session, "incoming");
    });
  }

  startSocket();

  // -----------------------------------------------------------------------
  // Stdin command processing
  // -----------------------------------------------------------------------

  const rl = readline.createInterface({ input: process.stdin });

  rl.on("line", async (line: string) => {
    let cmd: Record<string, any>;
    try {
      cmd = JSON.parse(line);
    } catch {
      emit({ type: "error", message: "Invalid JSON on stdin" });
      return;
    }

    const callId = String(cmd.call_id || "");
    const rec = callId ? callSessions.get(callId) : undefined;

    if (cmd.type === "send" && sock) {
      try {
        await sock.sendMessage(cmd.jid as string, { text: cmd.text as string });
      } catch (err: any) {
        emit({ type: "error", message: `Send failed: ${err.message}` });
      }
    } else if (cmd.type === "call.accept" && rec && !rec.ended) {
      try {
        await rec.session.accept({ audioSource: "silence", repeatAudio: false });
        emit({
          type: "call",
          action: "accepted",
          adapter: "whatsapp",
          call_id: callId,
        });
      } catch (err: any) {
        emit({
          type: "call",
          action: "error",
          adapter: "whatsapp",
          call_id: callId,
          message: `Accept failed: ${err?.message || err}`,
        });
      }
    } else if (cmd.type === "call.reject") {
      try {
        if (rec && !rec.ended) {
          await rec.session.reject(String(cmd.reason || "declined"));
        } else if (sock) {
          await sock.rejectCall(callId, undefined, String(cmd.reason || "declined"));
        }
      } catch (err: any) {
        emit({
          type: "call",
          action: "error",
          adapter: "whatsapp",
          call_id: callId,
          message: `Reject failed: ${err?.message || err}`,
        });
      }
    } else if (cmd.type === "call.end" && rec && !rec.ended) {
      try {
        await rec.session.end(String(cmd.reason || "completed"));
      } catch (err: any) {
        emit({
          type: "call",
          action: "error",
          adapter: "whatsapp",
          call_id: callId,
          message: `End failed: ${err?.message || err}`,
        });
      }
    } else if (cmd.type === "call.say" && rec && !rec.ended) {
      const filePath = makePaddedWav(String(cmd.wav_b64 || ""));
      if (!filePath) return;
      rec.files.push(filePath);
      const delay = cmd.then_end ? Number(cmd.speak_ms || 1500) + 600 : 0;
      if (rec.session._captureReady && rec.session._capturePtr && rec.session.engine) {
        playAudio(callId, filePath);
        scheduleEnd(callId, delay);
      } else {
        pendingAudio.set(callId, filePath);
        if (delay) pendingEnd.set(callId, delay);
      }
    } else if (cmd.type === "call.dial" && sock) {
      const requestId = String(cmd.request_id || "");
      const phone = String(cmd.phone || cmd.number || "").replace(/\D/g, "");
      try {
        if (!phone) throw new Error("Missing phone number");
        let jid = `${phone}@s.whatsapp.net`;
        try {
          if (typeof sock.onWhatsApp === "function") {
            const found = await sock.onWhatsApp(`+${phone}`);
            if (Array.isArray(found) && found[0]?.jid) jid = found[0].jid;
          }
        } catch {}
        const call = await sock.initiateCall(jid, {
          audioSource: "silence",
          repeatAudio: false,
          durationMs: Number(cmd.duration_ms || 300000),
        });
        if (!call || !call.callId) throw new Error("WhatsApp did not create a call");
        attachCall(call, "outgoing", { request_id: requestId });
      } catch (err: any) {
        emit({
          type: "call",
          action: "error",
          adapter: "whatsapp",
          request_id: requestId,
          message: `Dial failed: ${err?.message || err}`,
        });
      }
    } else if (cmd.type === "disconnect") {
      if (sock) {
        sock.end(undefined);
      }
      emit({ type: "status", status: "disconnected" });
      process.exit(0);
    }
  });

  rl.on("close", () => {
    if (sock) {
      sock.end(undefined);
    }
    process.exit(0);
  });
}

main().catch((err) => {
  emit({ type: "error", message: `Fatal: ${err.message}` });
  process.exit(1);
});
