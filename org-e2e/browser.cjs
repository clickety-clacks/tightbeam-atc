const assert = require('node:assert/strict');
const { chromium } = require('playwright');

async function savedSearch() {
  const browser = await chromium.launch({args: ['--enable-unsafe-swiftshader']});
  try {
    const page = await browser.newPage();
    page.on('pageerror', error => console.error(error));
    const url = process.argv[2];
    await page.goto(url, {waitUntil: 'domcontentloaded'});
    const query = 'scheduled deliveries';
    const search = page.locator('#search');
    const card = page.locator('#cards .term', {hasText: query});
    await page.locator('canvas').first().waitFor();
    await search.fill(query);
    await card.waitFor();
    await page.reload({waitUntil: 'domcontentloaded'});
    await card.click();
    assert.equal(await search.inputValue(), query);
    const deleted = page.waitForResponse(response =>
      response.request().method() === 'DELETE' && response.url().includes('/api/searches/'));
    await page.getByRole('button', {name: 'delete saved search'}).click();
    assert.equal((await deleted).status(), 200);
    assert.deepEqual(await (await page.request.get(url + '/api/searches')).json(), []);
    console.log('Chromium saved, reopened and deleted a search through the ATC service.');
  } finally {
    await browser.close();
  }
}

savedSearch().catch(error => { console.error(error); process.exitCode = 1; });
