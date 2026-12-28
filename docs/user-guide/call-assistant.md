# Call assistant

Ultron can answer phone calls through Twilio Voice, take voicemails, and call a
saved contact to say a message and report a yes or no answer. It works on macOS
and Windows because the server does the call work.

## Setup

1. Make a Twilio account and buy a voice phone number.
2. Put these values in `~/.openjarvis/cloud-keys.env` (or in the server
   environment):
   - `TWILIO_ACCOUNT_SID`
   - `TWILIO_AUTH_TOKEN`
   - `TWILIO_PHONE_NUMBER` (your Twilio number in E.164 form, like `+15551234567`)
3. Install the Twilio package if it is missing:

   ```bash
   uv sync --extra channel-twilio
   ```

   `Start Ultron.cmd` and `scripts/start.sh` now install it on the first run.
4. Start a public tunnel to the local server, for example:

   ```bash
   cloudflared tunnel --url http://127.0.0.1:8000
   ```

   Copy the `https://...` address.
5. In **Settings > Call assistant**:
   - Turn **Answer calls** on. Turn **Take messages** on to let callers leave
     a voicemail.
   - Set **Owner name**, **Greeting** and **Voicemail prompt** if you want
     your own words.
   - Paste the tunnel address into **Public URL** and click **Save**.
   - Calls answer with the local Ollama model on this PC by default. Keep
     **Ollama first (cloud backup)**, or pick a different local model in
     **Call model**. If Ollama is off, the cloud model answers as the backup.
   - Pick a **Voice** (for example Aditi for en-IN, or Matthew for en-US).
   - Add contacts under **Contacts**, for example `mummy` and `+919876543210`
     (always with the country code).
   - Optional: set **Forward number** (used when Answer calls is off, and for
     callers who say urgent or emergency), **Alert phone** (SMS alerts from
     your Twilio number), **Quiet hours** (calls go to voicemail) and
     **Blocked numbers**.
6. In the Twilio Console, open **Phone Numbers > your number > Voice** and set
   **A call comes in** to:

   ```
   <Public URL>/webhooks/twilio/voice
   ```

   Use HTTP POST. The Settings card shows the exact URL and has a Copy button.

## Live test

Run these with the project virtualenv while the server is running:

```bash
# 1. Check the setup and see what is missing.
.venv/bin/python scripts/test_call_assistant.py check

# 2. Test the incoming call, voicemail and transcript without a phone.
#    It sends signed fake Twilio webhooks to the local server.
.venv/bin/python scripts/test_call_assistant.py simulate

# 3. Check the Settings > Call assistant voicemail list.
#    The simulated voicemail says "This is a test voicemail."

# 4. Call your own phone from your Twilio number and talk to Ultron.
#    Say "Please take a message" and leave a short voicemail.

# 5. Place a real outbound call to a saved contact and answer yes or no.
.venv/bin/python scripts/test_call_assistant.py call mummy \
  --message "I am skipping dinner." --question "Is that okay?"
```

You can also use **Test call** in **Settings > Call assistant**: type a saved
contact or a phone number, the message and the yes or no question, then click
**Call now**. The answer shows under the fields and in the call list.

On Windows, run the same script with the Windows virtualenv path:

```powershell
.venv\Scripts\python.exe scripts\test_call_assistant.py check
.venv\Scripts\python.exe scripts\test_call_assistant.py simulate
.venv\Scripts\python.exe scripts\test_call_assistant.py call mummy --message "I am skipping dinner."
```

You can also ask Ultron by voice:

- "Open WhatsApp, call mummy, tell her I am skipping dinner, and tell me what
  she said yes or no."
- "Check my voicemails." (fast reply, no model call)

This is a normal Twilio phone call, not a WhatsApp voice call. "Open WhatsApp"
just opens the app first. If the WhatsApp app is not installed, Ultron opens
WhatsApp Web (`https://web.whatsapp.com`) in the default browser instead. That
works when you are already logged in to WhatsApp Web in that browser. Say
"open WhatsApp Web" to go straight to the browser.

## No Twilio account

Twilio Voice is a paid service. A real phone call needs some phone service
with an account. Ultron has no way to place a real call with no account and
no keys.

Without Twilio keys, "call mummy" still helps: Ultron opens the WhatsApp chat
with that number (`https://wa.me/<number>`). If WhatsApp Desktop is installed
it opens the app; otherwise it opens WhatsApp Web in the default browser,
where you are logged in. You press the voice call button there. Ultron cannot
join a WhatsApp voice call and cannot hear the answer, so it asks you what
was said. Tell Ultron the facts after the call and it can remember them.

You can test the whole call and voicemail flow for free, with no account, by
starting the server with any local test token and running the signed webhook
simulation:

```bash
TWILIO_AUTH_TOKEN=local-test-token .venv/bin/python scripts/test_call_assistant.py simulate
```

Start the server with the same `TWILIO_AUTH_TOKEN=local-test-token` value.

## How it works

- **Answer model**: calls use the local Ollama model first (`ULTRON_CALL_MODEL`
  overrides the default local model). The cloud model answers only when no
  model was chosen and Ollama fails or gives no text. Pick a model in
  **Call model** to use that model and no cloud backup.
- **Answer time limit**: the brain gets 8 seconds by default
  (`ULTRON_CALL_ANSWER_TIMEOUT`, 1 to 12 seconds) so the reply arrives before
  Twilio's about 15 second limit. A slow or failed brain falls back to
  voicemail.
- **Outbound calls**: Ultron says the message, asks the yes or no question,
  listens for the answer and reports yes, no or unclear. If the call is busy,
  has no answer or fails, Twilio's status callback wakes the tool early and it
  reports that. A late answer is spoken by the HUD and sent to Telegram and
  the alert phone by SMS.
- **Voicemails**: stored in `~/.openjarvis/call_messages.json`. New voicemails
  show a New badge in Settings until played or marked heard. The HUD announces
  them at once. When the transcription is ready, Telegram and the alert phone
  get one alert with the message text. The morning brief includes recent
  calls. Say "check my voicemails" for a fast spoken summary.
- **Voice and language**: the chosen Twilio Polly voice sets the spoken voice
  and the speech language (for example Aditi uses en-IN).
- **Urgent calls**: when a forward number is set, a caller who says urgent or
  emergency is connected to it. Blocked numbers are refused, both ways.
- **Quiet hours**: inside the quiet window, calls go straight to voicemail
  without ringing the brain. The window may cross midnight (22:00 to 07:00).
  Set both times, or clear both.
- **Privacy**: the caller never gets tools, so a stranger cannot control the PC.
  Recordings play through the local server so Twilio login stays on this PC.
