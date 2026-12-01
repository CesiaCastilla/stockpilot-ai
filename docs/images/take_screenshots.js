// The screenshots of the OpenAPI docs in the README, taken from a running API
// with the seed loaded. From the repository root, with the API at :8000:
//
//   docker run --rm --network host --user "$(id -u):$(id -g)" -e HOME=/tmp \
//     -v ./docs/images:/work -w /work mcr.microsoft.com/playwright:v1.65.1-noble \
//     sh -c "npm install --prefix /tmp playwright@1.65.1 && NODE_PATH=/tmp/node_modules node take_screenshots.js"
//
// As your user, so the images are yours; Playwright goes to /tmp, not here.
const { chromium } = require('playwright');

const base = process.env.BASE_URL || 'http://localhost:8000';

// Position in the whole page, not in the visible part of it.
const pageBox = (locator) =>
  locator.evaluate((el) => {
    const r = el.getBoundingClientRect();
    return { x: r.left + window.scrollX, y: r.top + window.scrollY, width: r.width, height: r.height };
  });

(async () => {
  // A unit a customer reserved, proposed to the dealer it is already at: it
  // breaks two rules, as a model that got it wrong would.
  const reserved = await (await fetch(`${base}/api/v1/units?status=reserved&limit=1`)).json();
  const unit = reserved.items[0];
  const proposal = {
    vin: unit.vin,
    destination_dealer_id: unit.dealer_id,
    reason: 'Este concesionario no tiene stock de esta versión y vende 3 por semana',
  };

  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  await page.goto(`${base}/docs`);
  await page.waitForSelector('.opblock');

  // The core of the project: transfer orders, network and agent runs.
  const sections = page.locator('.opblock-tag-section');
  const titles = await sections.locator('h3').allInnerTexts();
  const first = titles.findIndex((t) => t.trim().startsWith('transfer orders'));
  const last = titles.findIndex((t) => t.trim().startsWith('agent'));
  const top = await pageBox(sections.nth(first));
  const end = await pageBox(sections.nth(last));
  await page.screenshot({
    path: 'openapi.png',
    fullPage: true,
    clip: { x: top.x, y: top.y - 8, width: top.width, height: end.y + end.height - top.y + 16 },
  });

  const op = page.locator('.opblock-post').filter({
    has: page.locator('.opblock-summary-path[data-path="/api/v1/transfer-orders"]'),
  });
  await op.locator('.opblock-summary').click();
  await op.locator('button.try-out__btn').click();
  await op.locator('textarea.body-param__text').fill(JSON.stringify(proposal, null, 2));
  await op.locator('button.execute').click();
  const live = op.locator('.live-responses-table');
  await live.waitFor();
  // Up to the response body: its headers add nothing to the picture.
  const responseBody = live.locator('.response-col_description .highlight-code').first();
  // After executing, which draws them again: room for the five lines of the
  // body, not for twenty, and without the curl and URL that repeat it.
  await page.addStyleTag({
    content: `textarea.body-param__text { min-height: 0 !important; height: 110px !important; }
              .curl-command, .request-url { display: none !important; }`,
  });
  await page.waitForTimeout(500);

  const opBox = await pageBox(op);
  const liveBox = await pageBox(responseBody);
  await page.screenshot({
    path: 'transfer-rejected.png',
    fullPage: true,
    clip: { x: opBox.x, y: opBox.y, width: opBox.width, height: liveBox.y + liveBox.height - opBox.y + 12 },
  });
  await browser.close();
})();
