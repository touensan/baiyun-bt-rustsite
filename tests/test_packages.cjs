// Run with Playwright, node tests/test_packages.cjs. No panel or user credentials needed.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROME_BIN,chromiumSandbox:true});
  try {
    const page=await browser.newPage({viewport:{width:1080,height:760}});
    page.setDefaultTimeout(5000);
    const errors=[];
    page.on('pageerror',e=>errors.push(String(e)));
    const html=fs.readFileSync(path.join(__dirname,'../rustsite/index.html'),'utf8');
    await page.route('https://panel.test/**',r=>r.fulfill({contentType:'text/html',body:
      '<!doctype html><meta charset="utf-8"><style>body,html{margin:0;height:100%}</style>'+html}));
    await page.addInitScript(()=>{
      window.vite_public_request_token='fixture';
      window.ops=[];
      const offsets={},step=2*1024**2;
      let serial=0, interrupted=false;
      window.fetch=async(url,{body})=>{
        const req=JSON.parse(await body.get('options').text());
        const {op,ticket,offset,size,path}=req;
        window.ops.push(req);
        const ok=data=>Response.json({status:true,data});
        if(op==='overview')return ok({platform:{arch:'x86_64',systemd:true,nginx:true},sites:[],managerVersion:'3.1.0'});
        if(op==='marketCheck')return ok({checked:Date.now()/1000,source:'online',
          manager:{id:'rustsite',version:'3.2.0',minManager:'3.1.0',size:340000,notes:'在线更新'},
          apps:[{id:'pulse',name:'Pulse',category:'示例',description:'健康检查',version:'1.0.0',size:1000,minManager:'3.0.0',sha256:'demo'}],
          updates:[{id:'rustsite',latest:'3.2.0'}]});
        if(op==='marketDownload')return ok({ticket:'online',size:1000});
        if(op==='uploadLimits')return ok({available:8*1024**3,chunkSize:step});
        if(op==='upload'){
          const part=body.get('chunk'),id=ticket||'part'+(++serial);
          const hash=await crypto.subtle.digest('SHA-256',await part.arrayBuffer());
          if([...new Uint8Array(hash)].map(x=>x.toString(16).padStart(2,'0')).join('')!==req.chunkSha256||
             offset!==(offsets[id]||0)||part.size>step)throw Error('分片校验失败');
          offsets[id]=offset+part.size;
          if(id==='part1'&&offset===step&&!interrupted){
            interrupted=true;
            throw TypeError('Failed to fetch');
          }
          if(window.hold)await new Promise(resolve=>window.unblock=resolve);
          return ok({ticket:id,offset:offsets[id]});
        }
        if(op==='uploadStatus')return ok({ticket,size,offset:offsets[ticket]});
        if(op==='uploadCancel')return ok({cancelled:true});
        if(op==='browse')return ok({path,parent:'',items:path?[]:['/www/rust'],files:path?[
          {path:'/www/rust/browser.zip',size:3*1024**3},{path:'/www/rust/api.bin',size:7910}]:[]});
        if(op==='importPackage')return ok({ticket:'server',offset:3*1024**3,size:3*1024**3});
        if(op==='inspect')return ok({entries:['server'],entry:'server',fronts:[],dirs:[],args:[]});
        if(op==='appHttps')return ok({https:true});
        if(op==='appInstall'&&req.kind==='website')return ok({app:{name:'示例应用'},domain:req.domain,
          kind:req.kind,version:'1.0.0',revision:'abc',httpsOnly:req.enableHttps});
        if(op==='appInspect'||op==='appInstall')return ok({app:{id:ticket==='server'?'baiyun-browser':'pulse',
          check:'http',name:'示例应用',fields:[],access:ticket==='server'?'both':'project',schema:1,minManager:'3.0.0'},
          version:'1.0.0',entry:'server',kind:'project',domain:'pulse',fingerprint:'abc'});
        return Response.json({status:false,msg:'Unexpected '+op});
      };
    });
    const action=name=>page.locator('[data-do="'+name+'"]:visible').first();
    const ready=()=>page.locator('.brs-view[aria-busy=false]').waitFor();
    const ops=op=>page.evaluate(op=>window.ops.filter(x=>x.op===op),op);
    const zip=(name,size)=>({name,mimeType:'application/zip',buffer:Buffer.alloc(size)});
    const input=page.locator('[data-app-zip]');
    const shot=async name=>{
      assert(await page.locator('.brs-view').evaluate(el=>el.clientWidth>=el.scrollWidth));
      if(process.env.SHOTS)await page.screenshot({path:path.join(process.env.SHOTS,name+'.png'),animations:'disabled'});
    };
    await page.goto('https://panel.test/');
    await page.getByText('有 1 项更新').first().waitFor();
    assert.equal((await ops('managerUpgrade')).length,0);
    await action('updates').click();
    await action('manager-upgrade').waitFor();
    await ready();await shot('updates');
    await action('market').click();await action('market-get').waitFor();
    await ready();await shot('market');
    for(const width of [320,390,440,1366]){
      await page.setViewportSize({width,height:800});
      await page.evaluate(dark=>document.documentElement.classList.toggle('dark',dark),width<600);
      for(const op of ['updates','market']){
        await action(op).click();
        await ready();
        const header=page.locator('.brs-market-bar h2');
        await header.filter({hasText:op==='market'?'白云 Rust 应用市场':'检查更新'}).waitFor();
        assert(await header.evaluate(h=>h.offsetHeight<=Math.ceil(parseFloat(getComputedStyle(h).lineHeight))&&h.scrollWidth<=h.clientWidth));
        if(op==='market')await page.locator('.brs-catalog img').first().evaluate(i=>i.decode());
        if(width===390||width===1366)await shot(op+'-'+width);
      }
    }
    await page.setViewportSize({width:1080,height:760});
    await action('market-get').click();await page.locator('[data-app-form]').waitFor();
    assert.equal((await ops('marketDownload')).length,1);
    assert.equal((await ops('appInstall')).length,0);
    await page.reload();
    await action('quick').click();
    await input.setInputFiles([zip('pulse-linux-x86_64.zip',4194311),zip('demo.zip',643)]);
    await action('queue-retry').waitFor();
    await ready();
    assert.equal((await ops('appInstall')).length,0);
    assert.equal((await ops('upload')).length,3);
    assert.match(await page.locator('.brs-queue-item').first().textContent(),/重试可续传/);
    await shot('queue');
    await action('queue-retry').click();
    await page.locator('[data-app-form]').waitFor();
    assert.equal((await ops('uploadStatus')).length,1);
    assert.equal((await ops('upload')).at(-1).offset,4194304);
    assert.equal(await page.locator('[name=browserSandbox]').count(),0);
    await page.locator('[name=consent]').check();
    await page.locator('[data-app-form] [type=submit]').click();
    await action('quick').click();
    assert.equal(await page.locator('.brs-queue-item').count(),1);
    assert(!('browserSandbox' in (await ops('appInstall'))[0]));
    await action('queue-remove').click();
    await ready();
    assert.equal((await ops('uploadCancel')).length,1);
    await page.evaluate(()=>window.hold=true);
    await input.setInputFiles(zip('second.zip',2097160));
    await page.waitForFunction(()=>window.unblock);
    await action('pause-transfer').click();
    await page.evaluate(()=>{window.hold=false;window.unblock()});
    await ready();
    await action('queue-retry').click();
    await action('reselect').click();
    await page.setViewportSize({width:378,height:800});
    await page.evaluate(()=>document.documentElement.classList.add('dark'));
    await shot('picker');
    await action('package-folder').click();
    await page.locator('.brs-dirlist button').first().click();
    await action('use-package').waitFor();
    assert.equal(await page.locator('[data-do=use-package]').count(),1);

    await action('use-package').click();
    const sandbox=page.locator('[name=browserSandbox]');
    assert.equal(await sandbox.isChecked(),false);
    assert.equal((await ops('appInspect')).at(-1).size,3*1024**3);
    await sandbox.check();
    await page.locator('[name=consent]').check();
    await page.locator('[data-app-form] [type=submit]').click();
    await ready();
    assert.equal((await ops('appInstall')).at(-1).browserSandbox,true);
    await action('home').click();
    for(const secure of [false,true]){
      await action('quick').click();
      await action('package-folder').click();
      await page.locator('.brs-dirlist button').first().click();
      await action('use-package').click();
      await page.locator('[name=access]').selectOption('website');
      await page.locator('[name=domain]').fill('demo.example.com');
      const toggle=page.locator('[name=enableHttps]');
      assert.equal(await toggle.isChecked(),false);
      if(secure)await toggle.check();
      await page.locator('[name=consent]').check();
      const submit=page.locator('[data-app-form] [type=submit]');
      assert.equal(await submit.textContent(),secure?'安装并开启 HTTPS':'安装并启动');
      if(!secure)await shot('http');
      await submit.click();
      await page.locator('a[href="'+(secure?'https':'http')+'://demo.example.com/"]').waitFor();
      assert.equal((await ops('appInstall')).at(-1).enableHttps,secure);
      assert.equal((await ops('appHttps')).length,Number(secure));
      await action('home').click();
    }
    await action('add').click();
    await page.locator('[name=source][value=package]').check();
    await page.locator('[name=packagePath]').fill('/www/rust/api.bin');
    await action('scan').click();
    await ready();
    assert.equal(await page.locator('[name=entry]').inputValue(),'server');
    assert.equal((await ops('importPackage')).at(-1).path,'/www/rust/api.bin');
    assert.deepEqual(errors,[]);
    console.log('PASS batch, interruption/resume, pause, removal, server picker, path, consent, sandbox');
  } finally {await browser.close();}
})().catch(err=>{console.error(err); process.exitCode=1;});
