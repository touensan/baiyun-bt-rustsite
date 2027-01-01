// Run with Playwright, node tests/test_packages.cjs. No panel or user credentials needed.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROME_BIN,chromiumSandbox:process.env.BRS_NO_SANDBOX!=='1'});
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
        if(op==='overview')return ok({platform:{arch:'x86_64',systemd:true,nginx:true},sites:window.site?[window.site]:[],managerVersion:'3.1.0'});
        if(op==='logs')return ok({text:'HTTP 200'});
        if(['stop','restart','rollback','publish','settings','appUpdate'].includes(op)){
          const smooth=op!=='stop'&&!req.direct&&(req.smooth??window.site.smooth)&&(op!=='appUpdate'||window.newMode==='smooth');
          return ok({...window.site,smooth,message:smooth?'新版已接手，旧版正在处理完剩余请求':'操作完成'});
        }
        if(op==='appInspect'&&window.site)return ok({
          app:{...window.site.app,check:'http',fields:[],schema:1,minManager:'3.3.0',update:{mode:window.newMode,from:'1.4.0'}},
          version:'1.6.0',entry:'server',fingerprint:'abc'});
        if(op.startsWith('network')){
          const net=window.net||={line:'',custom:[]};
          if(op==='networkTest')return ok({results:['','https://hk.test',...req.custom].map((line,i)=>({line,ok:i>0&&line!=='https://dead.test',seconds:3-i}))});
          if(op==='networkSave'){if(req.custom.includes('bad'))return Response.json({status:false,msg:'代理地址格式不对'});Object.assign(net,{line:req.line,custom:req.custom});}
          return ok({...net,builtin:['https://hk.test'],mainland:true});
        }
        if(op==='marketCheck')return ok({checked:Date.now()/1000,source:'online',mainland:!!window.mainland,line:window.net?.line||'',
          manager:{id:'rustsite',version:'3.2.0',minManager:'3.1.0',size:340000,fallback:'https://pan.quark.cn/s/abc',notes:'在线更新'},
          apps:[{id:'pulse',name:'Pulse',category:'示例',description:'健康检查',version:'1.0.0',size:1000,minManager:'3.0.0',sha256:'demo'},{id:'new-app',name:'New',fallback:'https://pan.quark.cn/s/def',category:'示例',description:'仅有在线图标',version:'1.0.0',size:1000,minManager:'3.0.0',sha256:'demo',icon:'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"/>'}],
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
    assert.equal(await page.locator('.brs-catalog img').count(),2);
    assert.equal(await page.locator('.brs-catalog img').last().evaluate(async i=>{await i.decode();return i.naturalWidth}),8);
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
    // A mainland server leads with Quark until a mirror is chosen.
    await page.evaluate(()=>window.mainland=true);
    for(const width of [320,390,1366]){
      await page.setViewportSize({width,height:800});
      await page.evaluate(()=>window.net={line:'',custom:[]});
      await action('market').click();await ready();
      const card=page.locator('.brs-catalog article').last();
      assert.match(await card.locator('.brs-actions a').first().textContent(),/夸克下载/);
      assert.equal(await page.locator('.brs-hint').filter({hasText:'中国大陆'}).count(),1);
      assert.equal(await card.locator('[data-do=market-get]').getAttribute('class'),'brs-link');
      assert.equal(await page.locator('.brs-catalog article').first().locator('[data-do=market-get]').getAttribute('class'),'brs-soft');
      await shot('mainland-'+width);
      await action('updates').click();await ready();await shot('mainland-updates-'+width);
      await action('network').click();await page.locator('[data-lines]').waitFor();await ready();
      await page.locator('[name=proxy]').fill('bad');await page.keyboard.press('Enter');
      await page.getByText('代理地址格式不对').waitFor();await ready();
      for(const line of ['https://dead.test','https://my.test']){
        await page.locator('[name=proxy]').fill(line);await page.locator('[data-network] button').click();
        await page.locator('[name=line][value="'+line+'"]').waitFor();await ready();
      }
      await action('network-test').click();await page.getByText('最快的是 my.test').waitFor();await ready();
      assert.equal(await page.locator('[name=line]:checked').getAttribute('value'),'https://my.test');
      assert.equal(await page.locator('.brs-pill-bad').count(),2);
      await shot('network-'+width);
      await page.locator('[data-line="https://my.test"]').click();await ready();
      assert.equal(await page.locator('[name=line]:checked').getAttribute('value'),'');
      await page.locator('[name=line][value="https://hk.test"]').check();await page.getByText('已改用 hk.test').waitFor();await ready();
      await action('home').click();await action('market').waitFor();await ready();await shot('home-'+width);
      await action('market').click();await ready();
      assert.equal(await page.locator('.brs-hint').filter({hasText:'中国大陆'}).count(),0);
      assert.match(await page.locator('.brs-view').textContent(),/下载线路：hk\.test/);
      assert.match(await page.locator('.brs-catalog article').last().locator('.brs-actions a').last().textContent(),/夸克备用/);
    }
    await page.evaluate(()=>{window.mainland=false;window.net=null});
    await page.evaluate(()=>document.documentElement.classList.remove('dark'));
    await page.setViewportSize({width:1080,height:760});
    await action('market').click();await ready();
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
    await page.emulateMedia({reducedMotion:'reduce'});
    await page.clock.install();
    await page.reload();
    await ready();
    const site={domain:'demo.example.com',kind:'website',state:'active',mode:'running',route:true,
      websites:[{site:'demo.example.com',domains:[{name:'demo.example.com'}],siteId:12,note:'示例站点'}],
      version:'1.5.0',previous:'1.4.0',revision:'abc',env:[],args:[],port:18080,health:'/health',
      entry:'server',sourceDir:'/www/demo',dataDir:'/var/lib/demo',check:'http',smooth:true,rollbackSmooth:true,drainSeconds:60};
    const retiring={version:'1.4.0',seconds:12,limit:60},app={id:'pulse',name:'Pulse'};
    const setup=async props=>{
      await page.evaluate(s=>window.site=s,{...site,...props});
      await action('home').click();await ready();
    };
    const click=async op=>{await action(op).click();await ready()};
    const field=name=>page.locator('[name="'+name+'"]');
    const submit=async()=>{await page.locator('form [type=submit]').click();await ready()};
    const last=async op=>(await ops(op)).at(-1);
    const sent=async(op,expected)=>{
      const req=await last(op);
      assert.deepEqual(Object.fromEntries(['smooth','direct','drainSeconds'].filter(k=>k in req).map(k=>[k,req[k]])),expected);
    };
    const direct=async()=>{
      assert(!await field('direct').isChecked());
      await field('direct').check();
    };
    const text=()=>page.locator('.brs-view').innerText();
    const success='新版已接手，旧版正在处理完剩余请求';
    const tick=async()=>{await page.clock.fastForward(3100);await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>r())))};
    for(const width of [1366,1024,390,320])for(const dark of [false,true]){
      await page.setViewportSize({width,height:900});
      await page.evaluate(d=>document.documentElement.classList.toggle('dark',d),dark);
      const check=async name=>{
        const overflow=await page.locator('html,#brs-app,.brs-view,.brs-main,.brs-grid,.brs-form,.brs-confirm,.brs-facts,.brs-flow').evaluateAll(nodes=>
          nodes.filter(n=>n.scrollWidth>n.clientWidth+1).map(n=>[n.className,n.scrollWidth,n.clientWidth]));
        assert.deepEqual(overflow,[],name+' '+width+' '+JSON.stringify(overflow));
        if((width===1366&&!dark||width===390&&dark)&&['list','info','restart','settings','publish'].includes(name))await shot(name+'-'+width);
      };
      await setup({retiring,app});
      assert.match(await text(),/新版已接手，旧版收尾中/);
      assert(await page.locator('.brs-config').isDisabled());
      for(const op of ['restart','publish'])assert(await action(op).isDisabled());
      for(const op of ['stop','logs'])assert(await action(op).isEnabled());
      await check('list');
      await click('info');
      assert.match(await text(),/新版已接手，旧版收尾中[\s\S]*旧版 1.4.0，最长还需 48 秒/);
      for(const op of ['restart','publish','settings','rollback'])assert(await action(op).isDisabled());
      assert(await page.locator('.brs-main [data-do=publish]').isDisabled());
      await check('info');
      await page.evaluate(()=>window.site.retiring.seconds=57);await tick();
      assert.match(await text(),/最长还需 3 秒/);
      await click('logs');
      assert.match(await text(),/HTTP 200/);
      const before=(await ops('overview')).length;
      await tick();assert.equal((await ops('overview')).length,before);
      await click('info');await click('stop');await click('yes-stop');await sent('stop',{});
      await page.locator('input[type=search]').fill('demo');
      await page.evaluate(()=>window.site.retiring=null);await tick();
      assert.equal(await page.locator('input[type=search]').inputValue(),'demo');
      assert(await action('restart').isEnabled());
      await page.locator('input[type=search]').fill('');
      await setup({retiring});await click('add');
      await field('domain').fill('draft.example.com');
      const count=(await ops('overview')).length;
      await tick();
      assert.equal((await ops('overview')).length,count);
      assert.equal(await field('domain').inputValue(),'draft.example.com');
      await setup({retiring});await click('info');
      await page.evaluate(()=>window.site.retiring=null);await tick();
      for(const op of ['restart','publish','settings','rollback'])assert(await action(op).isEnabled());
      await click('restart');
      assert(await page.locator('[name=restartMode][value=smooth]').isChecked());
      assert.match(await text(),/访客不中断.*卡死.*短暂中断/);
      await check('restart');await click('yes-restart');await sent('restart',{});
      assert.equal(await page.locator('.brs-note span').first().textContent(),success);
      await click('restart');await page.locator('[name=restartMode][value=direct]').check();
      await click('yes-restart');await sent('restart',{direct:true});
      await click('info');await click('rollback');await check('rollback');
      assert.match(await text(),/访客不中断/);await direct();await click('yes-rollback');await sent('rollback',{direct:true});
      for(const op of ['settings','publish']){
        await click('info');await click(op);
        assert.match(await text(),/访客不中断/);
        assert.doesNotMatch(await text(),/发布将短暂重启|保存会重启/);
        assert(await field('smooth').isChecked());
        if(op==='publish'){await click('scan');await field('trusted').check()}
        await page.locator('.brs-main').evaluate(n=>n.scrollTop=0);
        if(op==='publish'&&width<600)await field('smooth').evaluate(n=>n.closest('.brs-field').scrollIntoView({block:'start'}));
        await check(op);
        const limit=field('drainSeconds');
        assert.equal(await limit.inputValue(),'60');
        for(const n of [4,5,600,601,5.5]){
          await limit.fill(String(n));
          assert.equal(await limit.evaluate(n=>n.checkValidity()),n===5||n===600);
        }
        await limit.fill('60');await direct();await submit();await sent(op,{direct:true});
      }
      await click('info');await click('settings');await submit();await sent('settings',{});
      await click('info');await click('settings');await field('drainSeconds').fill('90');
      await submit();await sent('settings',{drainSeconds:90});
      await click('info');await click('settings');await field('smooth').uncheck();
      assert(await field('drainSeconds').isHidden());await submit();await sent('settings',{smooth:false});
      await setup({retiring,state:'failed'});await click('info');
      for(const op of ['restart','publish','settings','rollback'])assert(await action(op).isEnabled());
      await setup({smooth:false});await click('info');await click('rollback');await direct();
      await setup({rollbackSmooth:false});await click('info');await click('rollback');assert.equal(await field('direct').count(),0);
      await setup({smooth:false});
      await click('restart');assert.match(await text(),/服务会短暂中断/);
      assert.equal(await field('restartMode').count(),0);
      await click('info');await click('settings');assert.match(await text(),/保存会重启/);
      await click('publish');assert.match(await text(),/发布将短暂重启/);
      await field('smooth').check();await field('drainSeconds').fill('120');
      await click('scan');await field('trusted').check();await submit();await sent('publish',{smooth:true,drainSeconds:120});
      for(const check of ['http','tcp','worker']){
        await setup({kind:'project',domain:'demo',websites:[],smooth:false,check});
        await click('info');await click('settings');assert.equal(await field('smooth').count(),0);
      }
      for(const [mode,force] of [['smooth',false],['smooth',true],['restart',false]]){
        await setup({app,update:'app',smooth:!force,version:force?'1.3.0':'1.5.0'});await click('info');await click('settings');
        assert.match(await text(),/由应用声明/);assert.equal(await field('smooth').count(),0);
        await page.evaluate(m=>window.newMode=m,mode);
        await click('publish');await input.setInputFiles(zip('pulse.zip',500));await page.locator('[data-app-form]').waitFor();await ready();
        await check('app-'+mode);
        assert.equal(await field('smooth').count(),0);
        if(mode==='smooth')assert.match(await text(),/支持平滑更新，符合条件时访客不中断/);
        else assert.match(await text(),/同意更新并重启/);
        if(force)await direct();
        await field('consent').check();await submit();await sent('appUpdate',force?{direct:true}:{});
        if(mode==='smooth'&&!force)assert((await text()).includes(success));
      }
    }
    assert.deepEqual(errors,[]);
    console.log('PASS smooth update, polling, restart, rollback, publish, settings, appUpdate, overflow: 1366/1024/390/320 light + dark');
    console.log('PASS batch, interruption/resume, pause, removal, server picker, path, consent, sandbox');
  } finally {await browser.close();}
})().catch(err=>{console.error(err); process.exitCode=1;});
