const {chromium} = require('playwright');
const fs = require('node:fs/promises');
const path = require('node:path');
const assert = require('node:assert/strict');
const base=process.env.PUBLIC_BASE_URL;
assert.match(base || '', /^http:\/\/(?:127\.0\.0\.1|localhost):\d+$/);
const roles=['admin','manager','planner','viewer'];
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  const results={};
  try {
    for(const role of roles){
      const context=await browser.newContext({viewport:{width:1366,height:840},acceptDownloads:true});
      const page=await context.newPage();
      const errors=[];
      page.on('pageerror',err=>errors.push(err.message));
      page.on('response',r=>{if(r.status()>=500) errors.push(r.status()+' '+new URL(r.url()).pathname)});
      await page.goto(base+'/login');
      const password = process.env['TEST_' + role.toUpperCase() + '_PASSWORD'];
      assert.ok(password, 'Set the local fixture password for ' + role);
      const email=role+'@supplypulse.io';
      await page.locator('#login-username').fill(email);
      await page.locator('#login-password').fill(password);
      await page.locator('#btn-login-submit').click();
      await page.locator('.ov-queue').waitFor();
      await page.locator('#live-notifications').getByText(/Live updates connected/).first().waitFor();
      await page.getByText('Inspect earlier stock and risk scores',{exact:true}).click();
      const history=page.locator('#history-result');
      await page.fill('#history-date','2026-02-31');
      await page.click('#history-go');
      await history.getByText(/Enter a date/).waitFor();
      await page.fill('#history-date','2026-10-31');
      await page.fill('#history-warehouse','W999');
      await page.click('#history-go');
      await history.getByText(/No stored scores/).waitFor();
      await page.fill('#history-warehouse','W01');
      await page.click('#history-go');
      await history.getByText('W01',{exact:true}).first().waitFor();
      assert.doesNotMatch(await history.innerText(),/W02/);
      await page.getByText('Inspect earlier stock and risk scores',{exact:true}).click();
      const links=await page.locator('.desktop-nav a').evaluateAll(els=>els.map(e=>[e.innerText,e.pathname]));
      assert.equal(links.length, {admin:13,manager:11,planner:11,viewer:9}[role]);
      results[role]={pages:[]};
      for(const [name,destination] of links){
        await page.locator('.desktop-nav').getByRole('link',{name,exact:true}).click();
        console.log(role,name);await page.waitForURL(base+destination);
        await page.waitForFunction(expected=>document.querySelector('.sp-breadcrumb strong')?.textContent===expected,name);
        await page.waitForFunction(()=>document.querySelector('main')?.innerText.trim().length>15);
        assert.doesNotMatch(await page.locator('main').innerText(),/403 Forbidden|API not reachable|Internal Server Error/i);
        results[role].pages.push(name);
        if(destination==='/app/scenarios'){
          for(const [id,val,msg] of [['delay','91','Delay'],['dem','-81','Demand change'],['bl','0','Bridge lead time']]){
            const field=page.locator('#sc-'+id);
            const prev=await field.inputValue();
            await field.fill(val);
            await page.click('#btn-sim');
            await page.locator('#sc-result [role=alert]').filter({hasText:msg+' '}).waitFor();
            await field.fill(prev);
          }
          await page.click('#btn-sim');
          await page.locator('#sc-result').getByText('30-day scenario comparison').waitFor();
          results[role].simulationRetry=true;
        }
        if(destination==='/app/monitoring'){
          await page.getByText(/Simulation monitoring/).first().waitFor();
          await page.getByText(/Supplier model in use/).first().waitFor();
        }
        if(destination==='/app/monitoring' && process.env.REHEARSAL_ARCHIVE==='1'){
          await page.getByText(/PortWatch replay from the evaluation saved on/).waitFor();
          await page.getByText(/1,742 sellers evaluated/).waitFor();
        }
        if(destination!='/app/health') continue;
        await page.getByText('Public observation history',{exact:true}).waitFor();
        const canExport=role!=='viewer', admin=role==='admin';
        assert.equal(await page.locator('#btn-export-powerbi').count(),Number(canExport));
        assert.equal(await page.locator('#btn-trigger-pipeline').count(),Number(admin));
        if(canExport){
          const download=page.waitForEvent('download');
          await page.locator('#btn-export-powerbi').click();
          const file=await download, json=JSON.parse(await fs.readFile(await file.path(),'utf8'));
          assert.match(json.as_of_date,/^\d{4}-\d{2}-\d{2}$/);
          assert.deepEqual(Object.keys(json.tables).sort(),['alert_backlog','stockpoint_inventory','supplier_risk']);
          for(const rows of Object.values(json.tables)) assert(Array.isArray(rows));
          results[role].exported=Object.keys(json.tables);
        }
        if(admin){
          await page.locator('#btn-trigger-pipeline').click();
          await page.getByText(/Submitted job #\d+/).waitFor();
          const job=page.locator('#pipeline-job-list tr').filter({hasText:'summary'}).first();
          await job.getByText('Success',{exact:true}).waitFor({timeout:60000});
          assert.match(await job.innerText(),/Run #\d+/);
          await page.reload();
          await job.getByText('Success',{exact:true}).waitFor();
          results[role].pipeline=await job.innerText();
        }
      }
      await page.locator('#btn-logout').click();
      await page.locator('#login-username').waitFor();
      assert.deepEqual(errors,[]);
      console.log(role,results[role].pages.length,'workspace pages passed');
      await context.close();
    }
    await fs.writeFile(path.join(process.env.REHEARSAL_OUTPUT || 'scratch','roles-continuous.json'),JSON.stringify(results,null,2));
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
