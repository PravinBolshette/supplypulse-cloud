// Read-only browser check. Run while the real-time synthetic stream has eligible work.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const base = 'http://localhost:8050';
async function check(browser, role, page, selector) {
  const p = await browser.newPage({viewport:{width:1440,height:900}});
  p.setDefaultTimeout(60000);
  const errors = [];
  p.on('pageerror', e => errors.push(e.message));
  p.on('response', r => { if (r.status() >= 500) errors.push(r.status()); });
  try {
    await p.goto(base+'/login');
    await p.fill('#login-username',role+'@supplypulse.io');
    await p.fill('#login-password',role[0].toUpperCase()+role.slice(1)+'Pass!2026');
    await p.click('#btn-login-submit');
    await p.waitForSelector('#overview-warehouse');
    await p.goto(base+'/app/'+page);
    await p.waitForSelector(selector);
    await p.locator('#mode-status').filter({hasText:'Last update'}).waitFor();
    await p.locator('#case-bell').filter({hasText:/Updates \(\d+\)/}).waitFor();
    await p.click('#case-bell');
    await p.waitForSelector('#case-read');
    const panel=await p.locator('#case-read').boundingBox();
    assert.ok(panel.y>=0 && panel.y<900 && panel.x>=0 && panel.x+panel.width<=1440);
    await p.click('#case-bell');
    if(role==='manager') await p.fill('#op-note','Unsaved note');
    const initial = await p.innerText('#mode-status');
    console.log(role,'before',initial);
    await p.waitForFunction(before => {
      const stamp=document.querySelector('#mode-status')?.innerText;
      return stamp?.includes('Last update') && stamp.split('Last update').pop().trim()!==before.split('Last update').pop().trim();
    },initial,{timeout:150000});
    console.log(role,'after',await p.innerText('#mode-status'));
    await p.waitForSelector(selector);
    if(role==='manager') assert.equal(await p.inputValue('#op-note'),'Unsaved note');
    if(role==='admin') {
      await p.locator('#ops-log').filter({hasText:'applied'}).waitFor();
      assert.match(await p.innerText('#ops-log'),/Running/);
    }
    assert.deepEqual(errors,[]);
  } finally {await p.close();}
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try {
    const results=await Promise.allSettled([
      check(browser,'planner','inventory','#stock-body'),
      check(browser,'manager','alerts','#alerts-table-container table'),
      check(browser,'viewer','overview','#overview-metrics'),
      check(browser,'admin','health','#ops-start')
    ]);
    for(const r of results) if(r.status==='rejected') throw r.reason;
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
