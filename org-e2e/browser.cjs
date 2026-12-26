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
    await page.locator('canvas').first().waitFor();
    const created = page.waitForResponse(response =>
      response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/searches');
    await search.fill(query);
    const response = await created;
    assert.equal(response.status(), 200);
    const [record] = (await response.json()).searches;
    assert.equal(record.query, query);
    const searchId = record.searchId;
    assert.ok(searchId);
    const saved = page.locator(`#cards [data-id="${searchId}"]`);
    await saved.waitFor();
    await page.reload({waitUntil: 'domcontentloaded'});
    await saved.locator('.term').click();
    assert.equal(await search.inputValue(), query);
    const deleted = page.waitForResponse(response =>
      response.request().method() === 'DELETE' && new URL(response.url()).pathname === `/api/searches/${searchId}`);
    await saved.getByRole('button', {name: 'delete saved search'}).click();
    assert.equal((await deleted).status(), 200);
    await saved.waitFor({state: 'detached'});
    const inventory = await page.request.get(url + '/api/searches');
    assert.equal(inventory.status(), 200);
    assert.ok(!(await inventory.json()).some(row => row.searchId === searchId));
    console.log('Chromium saved, reopened and deleted a search through the ATC service.');
  } finally {
    await browser.close();
  }
}

savedSearch().catch(error => { console.error(error); process.exitCode = 1; });
