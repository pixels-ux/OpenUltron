const { chromium } = require('playwright');
const URI = 'http://127.0.0.1:5173';
const path = require('path');

(async () => {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage();
  const log = (...args) => process.stdout.write(args.join(' ') + '\n');
  const errors = [];
  const postBodies = [];
  page.on('pageerror', (err) => errors.push(err.message));
  page.on('request', (req) => {
    if (req.method() === 'POST' && req.url().includes('/v1/ultron/quick_controls')) {
      postBodies.push(req.postData());
    }
  });

  try {
    await page.goto(URI + '/', { waitUntil: 'domcontentloaded', timeout: 30000 });
    await page.waitForTimeout(2000);

    const hasStore = await page.evaluate(() => Boolean(window.__ULTRON_STORE__ && window.__ULTRON_STORE__.getState));
    log(`STORE_EXPOSED ${hasStore}`);
    outputLog('store', hasStore);

    // Force Orb/Orbit closed through the exposed store, then open it.
    await page.evaluate(() => window.__ULTRON_STORE__.getState().setOrbOpen(false));
    await page.waitForTimeout(200);
    log(`ORBIT_COUNT_CLOSED ${(await page.$$('.orbit-orbit')).length}`);

    await page.evaluate(() => window.__ULTRON_STORE__.getState().setOrbOpen(true));
    await page.waitForTimeout(400);
    const orbOpenState = await page.evaluate(() => window.__ULTRON_STORE__.getState().orbOpen);
    log(`ORB_OPEN_STATE ${orbOpenState}`);
    const orbit = await page.$('.orbit-orbit');
    log(`ORBIT_COUNT_HOME ${(await page.$$('.orbit-orbit')).length}`);
    log(`ORBIT_VISIBLE_HOME ${orbit ? await orbit.isVisible() : false}`);

    // Hover opens the Quick settings panel.
    if (orbit) {
      await orbit.hover();
      await page.waitForTimeout(400);
      const panel = await page.$('.orbit-quick');
      log(`QUICK_SETTINGS_ON_HOVER ${panel ? await panel.isVisible() : false}`);

      // Typing box enters typing mode on focus.
      const input = await page.$('.orbit-quick input[aria-label="Write to Ultron"]');
      if (input) {
        await input.click();
        await page.waitForTimeout(150);
        const focused = await page.evaluate(() => document.activeElement === document.querySelector('.orbit-quick input[aria-label="Write to Ultron"]'));
        log(`WRITING_BOX_TYPING_MODE ${focused}`);
      } else {
        log('WRITING_BOX_TYPING_MODE false');
      }

      // Right-click toggles mute against the real backend state.
      const before = postBodies.length;
      await orbit.click({ button: 'right' });
      await page.waitForTimeout(400);
      const mutingPost = postBodies.slice(before).find((b) => b && b.includes('meeting_mode'));
      log(`RIGHT_CLICK_MUTE_POST ${Boolean(mutingPost)} ${mutingPost || ''}`);
      log(`NOTICE ${await page.evaluate(() => (document.querySelector('.orbit-quick-note')?.textContent || '').trim())}`);

      // Left-click opens /ultron.
      await orbit.click();
      await page.waitForTimeout(800);
      log(`CLICK_PATHNAME ${await page.evaluate(() => window.location.pathname)}`);
    }
  } catch (e) {
    log('CHECK_ERROR ' + e.message);
  } finally {
    log(`PAGE_ERRORS ${errors.length} ${JSON.stringify(errors)}`);
    await browser.close();
  }
})();
function outputLog(label, value) {
  process.stdout.write(`${label.toUpperCase()}=${value}\n`);
}
