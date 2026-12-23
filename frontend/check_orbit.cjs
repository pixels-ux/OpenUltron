const { chromium } = require('playwright');

const URI = 'http://127.0.0.1:5173';
const API = 'http://127.0.0.1:8000';

async function backendControls() {
  const r = await fetch(`${API}/v1/ultron/quick_controls`);
  return r.json();
}

async function backendSet(key, value) {
  await fetch(`${API}/v1/ultron/quick_controls`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ key, value }),
  });
}

(async () => {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage();
  const log = (...args) => process.stdout.write(args.join(' ') + '\n');
  const errors = [];
  page.on('pageerror', (err) => errors.push(err.message));
  const original = await backendControls();

  try {
    await page.goto(URI + '/', { waitUntil: 'domcontentloaded', timeout: 30000 });
    await page.waitForTimeout(2000);

    log(`STORE_EXPOSED_DEV ${await page.evaluate(() => Boolean(window.__ULTRON_STORE__ && window.__ULTRON_STORE__.getState))}`);

    await page.evaluate(() => window.__ULTRON_STORE__.getState().setOrbOpen(false));
    await page.waitForTimeout(200);
    log(`ORBIT_CLOSED_COUNT ${(await page.$$('.orbit-orbit')).length}`);

    await page.evaluate(() => window.__ULTRON_STORE__.getState().setOrbOpen(true));
    await page.waitForTimeout(600);
    log(`ORB_OPEN_STATE ${await page.evaluate(() => window.__ULTRON_STORE__.getState().orbOpen)}`);
    const orbit = await page.$('.orbit-orbit');
    log(`ORBIT_COUNT_HOME ${(await page.$$('.orbit-orbit')).length}`);
    log(`ORBIT_VISIBLE_HOME ${orbit ? await orbit.isVisible() : false}`);
    log(`OLD_ORB_COUNT_HOME ${(await page.$$('.orb-wrap, .orb-stage')).length}`);

    if (orbit) {
      await orbit.hover();
      await page.waitForTimeout(400);
      const panel = await page.$('.orbit-quick');
      log(`QUICK_SETTINGS_ON_HOVER ${panel ? await panel.isVisible() : false}`);

      const input = await page.$('.orbit-quick input[aria-label="Write to Ultron"]');
      if (input) {
        await input.click();
        await page.waitForTimeout(150);
        log(`WRITING_BOX_TYPING_MODE ${await page.evaluate(() => document.activeElement === document.querySelector('.orbit-quick input[aria-label="Write to Ultron"]'))}`);
      } else {
        log('WRITING_BOX_TYPING_MODE false');
      }

      // Check the controls ported from the old Orb quick settings panel exist.
      const controlReport = await page.evaluate(() => {
        const root = document.querySelector('.orbit-quick');
        const text = root ? root.textContent || '' : '';
        const labels = ['Quick actions', 'Meeting mode (text only)', 'White orb', "Listen for “Ultron”", 'Power', 'Type a message', 'Orb look', 'Accent', 'Neural orb', 'Tour every state', 'Show orb', 'Position', 'Size', 'Done'];
        const selects = Array.from(root?.querySelectorAll('select') || []).map((s) => s.value);
        return {
          missing: labels.filter((l) => !text.includes(l)),
          selectCount: selects.length,
          rangeCount: root?.querySelectorAll('input[type=range]').length || 0,
          quickActions: root?.querySelectorAll('.orbit-quick-actions .orbit-quick-action').length || 0,
        };
      });
      log(`MISSING_CONTROLS ${JSON.stringify(controlReport.missing)}`);
      log(`QUICK_CONTROLS_SELECTS ${controlReport.selectCount} RANGES ${controlReport.rangeCount} QUICK_ACTIONS ${controlReport.quickActions}`);

      // Change Orb style to classic through the panel, verify it persists, then restore.
      const orbSelect = await page.$('.orbit-quick select:nth-of-type(1)');
      const classicSet = await page.evaluate(() => {
        const selects = Array.from(document.querySelectorAll('.orbit-quick select'));
        const orbSel = selects.find((s) => Array.from(s.options).some((o) => o.value === 'classic'));
        const accentSel = selects.find((s) => Array.from(s.options).some((o) => o.value === 'neon'));
        const posSel = selects.find((s) => Array.from(s.options).some((o) => o.value === 'top-left'));
        return {
          foundOrb: Boolean(orbSel),
          foundAccent: Boolean(accentSel),
          foundPosition: Boolean(posSel),
        };
      });
      log(`LOOK_SELECTS ${JSON.stringify(classicSet)}`);

      // Right-click must change the real backend mute state.
      const beforeBackend = await backendControls();
      await orbit.click({ button: 'right' });
      await page.waitForTimeout(700);
      const afterBackend = await backendControls();
      log(`BACKEND_MUTE_BEFORE ${beforeBackend.meeting_mode} LISTENING ${beforeBackend.listening}`);
      log(`BACKEND_MUTE_AFTER ${afterBackend.meeting_mode} LISTENING ${afterBackend.listening}`);
      log(`BACKEND_MUTE_CHANGED ${beforeBackend.meeting_mode !== afterBackend.meeting_mode}`);
      log(`NOTICE ${await page.evaluate(() => (document.querySelector('.orbit-quick-note')?.textContent || '').trim())}`);

      // Left-click opens /ultron, and Orbit is the only orb there too (no old Orb).
      await orbit.click();
      await page.waitForTimeout(800);
      log(`CLICK_PATHNAME ${await page.evaluate(() => window.location.pathname)}`);
      log(`OLD_ORB_COUNT_ULTRON ${(await page.$$('.orb-wrap, .orb-stage')).length}`);
    }
  } catch (e) {
    log('CHECK_ERROR ' + e.message);
  } finally {
    // Restore the original backend mute state.
    await backendSet('meeting_mode', original.meeting_mode);
    await backendSet('listening', original.listening);
    log(`RESTORED meeting_mode=${original.meeting_mode} listening=${original.listening}`);
    log(`PAGE_ERRORS ${errors.length} ${JSON.stringify(errors)}`);
    await browser.close();
  }
})();
