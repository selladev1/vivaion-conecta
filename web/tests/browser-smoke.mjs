// Local browser tests: API responses are synthetic; payment providers are never contacted.
// All requests outside the local test origin are blocked.
import test, { after, before } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:net';
import { spawn } from 'node:child_process';
import { chromium } from 'playwright';

/** @type {import('node:child_process').ChildProcess | undefined} */
let server;
/** @type {import('playwright').Browser | undefined} */
let browser;
let origin = '';
let output = '';
/** @type {string[]} */
const browserErrors = [];
/** @type {string[]} */
const externalRequests = [];
before(async () => {
  const probe = createServer();
  await new Promise(resolve => probe.listen(0, '127.0.0.1', () => resolve(true)));
  const address = probe.address();
  assert.ok(address && typeof address !== 'string');
  const port = address.port;
  await new Promise((resolve, reject) => probe.close(error => error ? reject(error) : resolve(true)));
  origin = 'http://127.0.0.1:' + port;
  server = spawn(process.execPath, ['build/index.js'], {
    cwd: process.cwd(),
    env: {PATH:process.env.PATH,HOST:'127.0.0.1',PORT:String(port),ORIGIN:origin},
    stdio:['ignore','pipe','pipe']
  });
  server.stdout?.on('data', data => output += String(data));
  server.stderr?.on('data', data => output += String(data));
  let ready = false;
  for (let i=0; i<100; i++) {
    if (server.exitCode !== null) throw new Error('Local web process exited: ' + output);
    try { if ((await fetch(origin,{signal:AbortSignal.timeout(300)})).ok) {ready=true;break;} } catch {}
    await new Promise(resolve => setTimeout(resolve,50));
  }
  assert.equal(ready,true,'Local web process must answer');
  browser = await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE ? {executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE} : {})});
});
after(async () => {
  await browser?.close();
  server?.kill('SIGTERM');
  assert.deepEqual(externalRequests,[],'No request may reach external infrastructure');
  assert.deepEqual(browserErrors,[],'No uncaught browser exception');
});
/** @param {unknown} data @param {number} [status] */
const json = (data,status=200) => ({status,contentType:'application/json',body:JSON.stringify(data)});
const catalog = {
  professions:{fono:'Fonoaudiologia'},audiences:{criancas:'Crianças'},topics:{linguagem:'Linguagem'},
  cities:['São Paulo / SP'],has_public_professionals:true,
  profession_requirements:[{code:'fono',label:'Fonoaudiologia',classification:'regulated',council_name:'Conselho',
    requires_registration:true,registry_name_required:true,registry_number_required:true,registry_state_required:true,
    required_document_types:['professional_registration'],guidance:'Confira o registro.'}]
};
/** @param {(path: string, request: import('playwright').Request) => ReturnType<typeof json> | undefined | Promise<ReturnType<typeof json> | undefined>} responder */
async function localPage(responder) {
  assert.ok(browser);
  const context = await browser.newContext();
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) {externalRequests.push(url.origin);await route.abort();return;}
    if (url.pathname.startsWith('/api/') || url.pathname === '/synthetic-sdk.js') {
      await route.fulfill(await responder(url.pathname,route.request()) ?? json({detail:'Unexpected synthetic request'},501));
    } else await route.continue();
  });
  const page = await context.newPage();
  page.on('pageerror', error => browserErrors.push(error.message));
  page.setDefaultTimeout(5000);
  return page;
}
test('new Conecta accounts use Vivaion identity when OIDC is enabled',async()=>{
  const page=await localPage(path=>{
    if(path==='/api/v1/auth/vivaion/status')return json({enabled:true,signup_available:true});
    if(path==='/api/v1/auth/me')return json({detail:'Autenticação necessária'},401);
  });
  await page.goto(origin+'/conta?mode=register');
  await page.getByRole('heading',{name:'Comece seu cadastro.'}).waitFor();
  const signup=page.getByRole('link',{name:/Criar com a identidade Vivaion/});
  await signup.waitFor();
  assert.equal(await signup.getAttribute('href'),'/api/v1/auth/vivaion/start');
  assert.equal(await page.locator('form').count(),0,'local email/password registration is hidden for canonical signup');
  assert.equal(await page.getByRole('textbox',{name:'E-mail'}).count(),0);
  await page.context().close();
});

test('new Conecta accounts do not start Identity signup before Product enables provisioning',async()=>{
  const page=await localPage(path=>{
    if(path==='/api/v1/auth/vivaion/status')return json({enabled:true,signup_available:false});
    if(path==='/api/v1/auth/me')return json({detail:'Autenticação necessária'},401);
  });
  await page.goto(origin+'/conta?mode=register');
  await page.getByRole('heading',{name:'Comece seu cadastro.'}).waitFor();
  await page.getByRole('alert').getByText('O cadastro com a identidade Vivaion está temporariamente indisponível.').waitFor();
  assert.equal(await page.getByRole('link',{name:/Criar com a identidade Vivaion/}).count(),0);
  assert.equal(await page.locator('form').count(),0);
  await page.context().close();
});

test('search paginates and retains submitted filters', async () => {
  /** @type {{query: string, page: number}[]} */
  const searches=[];
  const page=await localPage((path,request) => {
    if(path==='/api/v1/public/catalog') return json(catalog);
    if(path==='/api/v1/public/search') {
      const body=request.postDataJSON();searches.push(body);
      const start=(body.page-1)*12;
      return json({total:13,interpretation:{message:''},items:Array.from({length:body.page===1?12:1},(_,i)=>({
        id:String(start+i+1),name:'Profissional '+(start+i+1),profession:'fono',headline:'Atendimento sintético',
        city:'São Paulo',state:'SP',modes:['online'],audiences:['criancas'],topics:['linguagem'],badges:[],
        gamification_points:0,is_vivaion_student:false
      }))});
    }
  });
  await page.goto(origin);
  await page.getByRole('heading',{name:'Profissional 1',exact:true}).waitFor();
  await page.getByRole('button',{name:'Próxima →'}).click();
  await page.getByRole('heading',{name:'Profissional 13',exact:true}).waitFor();
  await page.getByLabel('O que você procura?').fill('linguagem');
  await page.getByRole('button',{name:'Buscar',exact:false}).click();
  await page.getByRole('heading',{name:'Profissional 1',exact:true}).waitFor();
  await page.getByLabel('O que você procura?').fill('texto ainda não enviado');
  await page.getByRole('button',{name:'Próxima →'}).click();
  await page.getByRole('heading',{name:'Profissional 13',exact:true}).waitFor();
  const lastSearch = searches.at(-1);
  assert.ok(lastSearch);
  assert.equal(lastSearch.query,'linguagem');assert.equal(lastSearch.page,2);
  assert.equal(await page.getByRole('button',{name:'Próxima →'}).isDisabled(),true);
  assert.equal(await page.getByRole('link',{name:'Ver perfil e contato'}).getAttribute('href'),'/profissional/13');
});
test('profile reloads after same-route client navigation',async()=>{
  const page=await localPage(path=>{
    if(path.startsWith('/api/v1/public/professionals/')){
      const id=path.split('/').at(-1);
      return json({id,name:'Profissional '+id,profession_label:'Fonoaudiologia',photo_url:null,headline:'Perfil sintético',
        about:'Descrição sintética de perfil.',education:'',experience:'',city:'São Paulo',state:'SP',topics:[],audiences:[],
        modes:['online'],accepting:true,registration_verified:false,is_vivaion_student:false,badges:[],
        gamification_points:0,public_contact_whatsapp:null});
    }
  });
  await page.goto(origin+'/profissional/1');
  await page.getByRole('heading',{name:'Profissional 1',exact:true}).waitFor();
  await page.evaluate(()=>{
    const link=document.createElement('a');link.href='/profissional/2';link.textContent='Próximo perfil sintético';document.body.appendChild(link);
  });
  await page.getByRole('link',{name:'Próximo perfil sintético'}).click();
  await page.getByRole('heading',{name:'Profissional 2',exact:true}).waitFor();
  assert.equal(await page.getByRole('heading',{name:'Profissional 1',exact:true}).count(),0);
});
test('draft taxonomy persists and unsaved edits block submission',async()=>{
  /** @type {Record<string, unknown> | undefined} */
  let saved;
  const content={display_name:'Profissional Sintético',headline:'Atendimento para teste local',city:'São Paulo',state:'SP',
    about:'Descrição sintética para verificar o formulário profissional.',modes:['online'],audiences:['criancas'],
    topics:['linguagem'],accepting:true,registry_name:'Conselho',registry_number:'TESTE',registry_state:'SP'};
  const page=await localPage((path,request)=>{
    if(path==='/api/v1/auth/me')return json({account_id:'synthetic',email:'synthetic@example.test'});
    if(path==='/api/v1/public/catalog')return json(catalog);
    if(path==='/api/v1/referrals/code')return json({referral_url:''});
    if(path==='/api/v1/professionals/draft'){
      if(request.method()==='PUT'){saved=request.postDataJSON();return json({version_id:'version-synthetic'});}
      return json({version_id:'version-synthetic',profession_code:'fono',content});
    }
    if(path==='/api/v1/professionals/status')return json({professional_status:'draft',versions:[{version_id:'version-synthetic',
      status:'draft',documents:[{document_id:'document-synthetic',scan_status:'clean',media_type:'application/pdf',
      size_bytes:100,document_type:'professional_registration'}]}],product_access_seals:[],completed_course_seals:[]});
  });
  await page.goto(origin+'/profissional/rascunho');
  await page.getByRole('button',{name:'Continuar'}).waitFor();
  const submit=page.getByRole('button',{name:'Enviar perfil para avaliação humana'});
  assert.equal(await submit.isEnabled(),true);
  await page.getByLabel('Cidade').fill('');
  await page.getByRole('button',{name:'Continuar'}).click();
  assert.equal(await page.getByRole('heading',{name:'Identificação profissional'}).count(),1);
  assert.equal(await page.getByLabel('Cidade').evaluate((field)=>field instanceof HTMLInputElement && field.validity.valid),false);
  await page.getByLabel('Cidade').fill('São Paulo');
  await page.getByRole('button',{name:'Continuar'}).click();
  await page.getByRole('heading',{name:'Atendimento e busca'}).waitFor();
  for(const label of ['Online','Crianças','Linguagem'])assert.equal(await page.getByRole('checkbox',{name:label,exact:true}).isChecked(),true);
  await page.getByRole('checkbox',{name:'Presencial',exact:true}).check();
  assert.equal(await submit.isDisabled(),true);
  await page.getByRole('button',{name:'Continuar'}).click();
  await page.getByRole('button',{name:'Continuar'}).click();
  await page.getByRole('heading',{name:'Contato e autorizações'}).waitFor();
  await page.getByRole('button',{name:'Salvar rascunho',exact:false}).click();
  await page.getByText('Rascunho salvo. Ele continua privado e ainda não foi enviado para avaliação.').waitFor();
  assert.ok(saved);
  assert.deepEqual(saved.modes,['online','presencial']);assert.deepEqual(saved.audiences,['criancas']);
  assert.deepEqual(saved.topics,['linguagem']);assert.equal(saved.accepting,true);
  assert.equal(await submit.isEnabled(),true);
});

test('approved professional profile is prefilled and edits preserve the public snapshot', async () => {
  const content={display_name:'Dra. Marina Teste',headline:'Comunicação e linguagem',city:'Cascavel',state:'PR',
    about:'Atendimento sintético para validar a prévia e edição do perfil aprovado.',education:'Formação sintética',
    experience:'Experiência sintética',modes:['online'],audiences:['criancas'],topics:['linguagem'],accepting:true,
    registry_name:'Conselho sintético',registry_number:'TESTE',registry_state:'PR',public_contact_consent:false,
    public_photo_consent:false};
  /** @type {{display_name?: string} | undefined} */
  let saved;
  const page=await localPage((path,request)=>{
    if(path==='/api/v1/auth/me')return json({account_id:'synthetic',email:'synthetic@example.test'});
    if(path==='/api/v1/public/catalog')return json(catalog);
    if(path==='/api/v1/referrals/code')return json({referral_url:''});
    if(path==='/api/v1/professionals/draft'&&request.method()==='GET')return json({status:'approved',version_id:null,
      source_version_id:'approved-version',profession_code:'fono',content});
    if(path==='/api/v1/professionals/status')return json({professional_id:'synthetic-profile',professional_status:'approved',
      versions:[saved ? {version_id:'new-draft-version',status:'draft',documents:[{document_id:'approved-doc',scan_status:'clean',
        media_type:'application/pdf',size_bytes:1000,document_type:'professional_registration',reused_from_approved_version:true}]} :
        {version_id:'approved-version',status:'approved',documents:[{document_id:'approved-doc',scan_status:'clean',
        media_type:'application/pdf',size_bytes:1000,document_type:'professional_registration'}]}],product_access_seals:[],completed_course_seals:[]});
    if(path==='/api/v1/professionals/draft'&&request.method()==='PUT'){
      saved=request.postDataJSON();return json({status:'draft',version_id:'new-draft-version'});
    }
  });
  await page.setViewportSize({width:1280,height:900});
  await page.goto(origin+'/profissional/rascunho');
  await page.getByLabel('Nome profissional').waitFor();
  assert.equal(await page.getByLabel('Nome profissional').inputValue(),'Dra. Marina Teste');
  await page.getByText('Seu perfil aprovado foi carregado.',{exact:false}).waitFor();
  await page.getByRole('heading',{name:'Dra. Marina Teste'}).waitFor();
  await page.getByText('Versão pública aprovada',{exact:true}).waitFor();
  await page.getByRole('button',{name:'Continuar'}).click();
  await page.getByRole('button',{name:'Continuar'}).click();
  await page.getByRole('button',{name:'Continuar'}).click();
  await page.getByRole('button',{name:'Salvar rascunho',exact:false}).click();
  await page.getByText('Rascunho salvo. Ele continua privado e ainda não foi enviado para avaliação.',{exact:true}).waitFor();
  assert.ok(saved);assert.equal(saved.display_name,'Dra. Marina Teste');
  assert.equal(await page.getByText('mantido da versão aprovada',{exact:false}).count(),1);
  await page.setViewportSize({width:390,height:844});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true,'profile editor should not overflow horizontally on mobile at 390px');
  const previewToggle=page.getByRole('button',{name:'Ver prévia do perfil'});
  await previewToggle.click();
  assert.equal(await page.getByRole('button',{name:'Fechar prévia',exact:true}).getAttribute('aria-expanded'),'true');
  await page.getByLabel('Prévia do perfil público').waitFor();
  await page.getByRole('button',{name:'Fechar prévia'}).click();
});

test('document upload refreshes private list and removal restores the empty state', async () => {
  /** @type {{document_id:string,scan_status:string,media_type:string,size_bytes:number,document_type:string}[]} */
  let docs=[];
  const page=await localPage((path,request)=>{
    if(path==='/api/v1/auth/me')return json({account_id:'synthetic',email:'synthetic@example.test'});
    if(path==='/api/v1/public/catalog')return json(catalog);
    if(path==='/api/v1/referrals/code')return json({referral_url:''});
    if(path==='/api/v1/professionals/draft'&&request.method()==='GET')return json({version_id:'version-upload',profession_code:'fono',content:{
      display_name:'Pessoa sintética',headline:'Atendimento de teste local',city:'São Paulo',state:'SP',about:'Descrição sintética para validar o fluxo privado de documentos.',
      registry_name:'Conselho sintético',registry_number:'TESTE',registry_state:'SP'}});
    if(path==='/api/v1/professionals/draft'&&request.method()==='PUT')return json({version_id:'version-upload'});
    if(path==='/api/v1/professionals/status')return json({professional_status:'draft',versions:[{version_id:'version-upload',status:'draft',documents:docs}],product_access_seals:[],completed_course_seals:[]});
    if(path==='/api/v1/professionals/documents'&&request.method()==='POST'){
      const body=request.postDataBuffer();
      if(body?.toString()==='bad')return json({detail:'unsupported'},415);
      docs=[{document_id:'document-upload',scan_status:'clean',media_type:'application/pdf',size_bytes:body?.length??0,document_type:'professional_registration'}];
      return json({message:'Documento recebido e verificado.'});
    }
    if(path==='/api/v1/professionals/documents/document-upload'&&request.method()==='DELETE'){
      docs=[];return json({ok:true});
    }
  });
  await page.goto(origin+'/profissional/rascunho');
  await page.getByRole('button',{name:'Continuar'}).click();
  await page.getByRole('button',{name:'Continuar'}).click();
  await page.getByRole('button',{name:'Continuar'}).click();
  await page.getByRole('button',{name:'Salvar rascunho',exact:false}).click();
  await page.getByRole('heading',{name:'Documentos profissionais'}).waitFor();
  const file=page.locator('input[type="file"]');
  await file.setInputFiles({name:'comprovante.pdf',mimeType:'application/pdf',buffer:Buffer.from('%PDF synthetic content')});
  await page.getByRole('button',{name:'Enviar documento'}).click();
  await page.getByText('Documento recebido e verificado.',{exact:true}).waitFor();
  await page.getByText('mantido da versão aprovada',{exact:false}).waitFor().catch(()=>{});
  await page.locator('.documents li').getByText('Verificado',{exact:false}).waitFor();
  assert.equal(await file.inputValue(),'');
  assert.equal(await page.getByRole('button',{name:'Enviar perfil para avaliação humana'}).isEnabled(),true);
  await page.getByRole('button',{name:'Remover'}).click();
  await page.getByText('Documento removido do rascunho.',{exact:true}).waitFor();
  await page.getByText('Nenhum documento enviado para este rascunho.',{exact:true}).waitFor();
  await file.setInputFiles({name:'comprovante.pdf',mimeType:'application/pdf',buffer:Buffer.from('bad')});
  await page.getByRole('button',{name:'Enviar documento'}).click();
  await page.getByText('Formato não aceito. Envie uma imagem JPG ou PNG, ou um documento PDF.',{exact:true}).waitFor();
  assert.equal(docs.length,0);
  await page.context().close();
});

test('Eduzz checkout status renders without provider SDK and refresh never creates a payment',async()=>{
  let reads=0;
  /** @type {string[]} */
  const mutations=[];
  const page=await localPage((path,request)=>{
    if(request.method()!=='GET')mutations.push(path);
    if(path.endsWith('/checkout-config'))return json({enabled:true,provider:'eduzz',selected_provider:'eduzz',
      price_cents:990,billing_interval:'month',reason:null});
    if(path==='/api/v1/account/subscription/checkout/attempt-synthetic'){
      reads++;return json({attempt_id:'attempt-synthetic',provider:'eduzz',status:reads===1?'processing':'active',amount_cents:990});
    }
  });
  await page.addInitScript(()=>localStorage.setItem('conecta-checkout-attempt','attempt-synthetic'));
  await page.goto(origin+'/conta/assinar');
  await page.getByRole('button',{name:'Atualizar situação do pedido'}).waitFor();
  assert.equal(await page.getByRole('button',{name:'Checkout já iniciado'}).isDisabled(),true);
  assert.equal(await page.locator('[data-appmax-checkout]').count(),0);
  await page.getByRole('button',{name:'Atualizar situação do pedido'}).click();
  await page.getByText('Assinatura ativa. Seu acesso comercial foi atualizado.',{exact:true}).waitFor();
  assert.equal(reads,2);assert.deepEqual(mutations,[]);
  assert.equal(await page.getByRole('button',{name:'Continuar para pagamento seguro →'}).count(),0);
});


test('human reviewer sees candidate fields and cannot approve quarantine', async () => {
  const page = await localPage((path, request) => {
    if (path === '/api/v1/public/catalog') return json(catalog);
    if (path === '/api/v1/admin/reviews') {
      const number = new URL(request.url()).searchParams.get('page') ?? '1';
      return json({page:Number(number),pages:2,total:2,items:[{
        professional_id:'synthetic-'+number,version_id:'version-'+number,version_number:1,profession_code:'fono',submitted_at:null,
        public_profile:{display_name:'Revisão sintética '+number,headline:'Atuação para teste local',city:'São Paulo',state:'SP',
          about:'Perfil inteiramente sintético para teste.',education:'Formação sintética',experience:'Experiência sintética',
          modes:['online'],audiences:['criancas'],topics:['linguagem'],accepting:true,registry_name:'Conselho',registry_number:'TESTE',
          registry_state:'SP',public_contact_consent:false,public_photo_consent:false},
        documents:{count:1,scan_statuses:['quarantined'],items:[{document_id:'doc-synthetic',scan_status:'quarantined',document_type:'diploma'}]}
      }]});
    }
  });
  await page.goto(origin+'/admin/avaliacoes');
  await page.getByRole('heading',{name:'Revisão sintética 1'}).waitFor();
  await page.getByText('Formação sintética',{exact:true}).waitFor();
  await page.getByText('Linguagem',{exact:true}).waitFor();
  assert.equal(await page.getByRole('button',{name:'Aprovar',exact:true}).isDisabled(),true);
  assert.equal(await page.getByRole('link',{name:'Diploma ou formação 1'}).count(),0);
  await page.getByRole('button',{name:'Próxima →'}).click();
  await page.getByRole('heading',{name:'Revisão sintética 2'}).waitFor();
});

test('account distinguishes preserved paid days from unverified provider billing date',async()=>{
  const page=await localPage((path)=>{
    if(path==='/api/v1/account/overview')return json({
      account:{email:'synthetic-credit@example.test',status:'active'},
      student:{linked:true,benefit_status:'active',benefit_starts_at:null,benefit_days_until_start:null,benefit_expires_at:'2027-01-05T12:00:00Z',benefit_days_remaining:46},
      gamification:{points_total:0,verified_referrals:0,points_history:[],badges:[]},
      student_products:[],course_completions:[],
      paid_balance:[{remaining_seconds:5*86400,protected_until:'2027-01-10T12:00:00Z',state:'held'}]
    });
    if(path==='/api/v1/referrals/code')return json({referral_url:''});
  });
  await page.goto(origin+'/conta/painel');
  await page.getByRole('heading',{name:'Mensalidade já paga: tempo preservado'}).waitFor();
  await page.getByText('5 dia(s) de tempo restante',{exact:false}).waitFor();
  await page.getByText('Saldo guardado',{exact:true}).waitFor();
  await page.getByText('não comprova um agendamento da Appmax',{exact:false}).waitFor();
});


test('account explains legacy student benefits scheduled for the launch date',async()=>{
  const page=await localPage((path)=>{
    if(path==='/api/v1/account/overview')return json({
      account:{email:'synthetic-legacy@example.test',status:'active'},
      student:{linked:true,benefit_status:'scheduled',benefit_starts_at:'2026-12-07T03:00:00Z',benefit_days_until_start:10,benefit_expires_at:'2027-12-07T03:00:00Z',benefit_days_remaining:375},
      gamification:{points_total:0,verified_referrals:0,points_history:[],badges:[]},
      student_products:[{nature:'pos_graduacao',released_at:'2025-08-11T12:43:08Z',benefit_months:12}],
      course_completions:[],paid_balance:[]
    });
    if(path==='/api/v1/referrals/code')return json({referral_url:''});
  });
  await page.goto(origin+'/conta/painel');
  await page.getByRole('heading',{name:'Começa em 10 dias'}).waitFor();
  await page.getByText('Seu período gratuito começa em 07/12/2026 e vai até 07/12/2027.',{exact:false}).waitFor();
});


test('Vivaion identity linking requires explicit consent and hands off to OIDC', async () => {
  let linkPayload;
  const authorizationUrl = origin + '/synthetic-oidc/authorize?client_id=conecta-hml&scope=openid';
  const page = await localPage((path, request) => {
    if (path === '/api/v1/account/overview') return json({
      account: { email: 'synthetic-link@example.test', status: 'active' },
      student: { linked: false, benefit_status: 'none', benefit_starts_at: null, benefit_days_until_start: null, benefit_expires_at: null, benefit_days_remaining: null },
      gamification: { points_total: 0, verified_referrals: 0, points_history: [], badges: [] },
      student_products: [], course_completions: [], paid_balance: [],
    });
    if (path === '/api/v1/auth/me') return json({
      account_id: 'synthetic-account',
      vivaion_identity: { enabled: true, linked: false },
    });
    if (path === '/api/v1/referrals/code') return json({ referral_url: '' });
    if (path === '/api/v1/auth/vivaion/link' && request.method() === 'POST') {
      linkPayload = request.postDataJSON();
      return json({ authorization_url: authorizationUrl });
    }
  });

  await page.goto(origin + '/conta/painel');
  await page.getByRole('heading', { name: 'Identidade Vivaion' }).waitFor();
  const consent = page.getByRole('checkbox');
  const connect = page.getByRole('button', { name: 'Conectar identidade Vivaion' });
  assert.equal(await connect.isDisabled(), true);
  await consent.check();
  assert.equal(await connect.isDisabled(), false);
  await Promise.all([
    page.waitForURL(url => url.pathname === '/synthetic-oidc/authorize'),
    connect.click(),
  ]);
  assert.deepEqual(linkPayload, { consent: true });
  assert.equal(new URL(page.url()).searchParams.get('client_id'), 'conecta-hml');
});
