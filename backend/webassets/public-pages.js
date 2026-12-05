'use strict';
(function (root) {
  const mediaId = /^[a-f0-9]{64}$/;
  const destinations = new Set(['/', '/account', '/app', '/app/', '/delete-account', '/docs', '/download', '/early-access', '/faq', '/plans', '/privacy', '/status', '/support', '/terms']);
  const record = value => !!value && typeof value === 'object' && !Array.isArray(value);
  const textFields = value => record(value) && Object.values(value).every(field => typeof field === 'string');

  function safeLink(value) {
    if (typeof value !== 'string' || /[\s\\\u0000-\u001f\u007f]/u.test(value)) return null;
    if (/^#[a-z][a-z0-9-]*$/.test(value)) return value;
    if (value.startsWith('/') && !value.startsWith('//')) {
      return destinations.has(value.split(/[?#]/, 1)[0]) ? value : null;
    }
    try {
      const url = new URL(value);
      if (value.startsWith('https://') && url.protocol === 'https:' && url.port !== '0' && !url.username && !url.password) return value;
    } catch { /* Invalid destinations have no visible link. */ }
    return null;
  }

  function previewUrl(document, value) {
    const href = safeLink(value);
    if (!href) return null;
    const code = document.createElement('code');
    code.dir = 'ltr';
    code.textContent = href;
    return code;
  }

  function renderBlock(document, block, {source, mediaPath, preview = false} = {}) {
    function element(tag, value, className) {
      const node = document.createElement(tag);
      if (typeof value === 'string') node.textContent = value;
      if (className) node.className = className;
      return node;
    }
    if (!block || typeof block !== 'object') return null;
    if (block.kind === 'source') return textFields(block.fields) ? source?.(block) || null : null;
    if (block.kind === 'text') {
      const section = element('section', undefined, 'help-prose public-editorial-text');
      if (block.title) section.append(element('h2', block.title));
      section.append(element('p', block.body));
      return section;
    }
    if (block.kind === 'link') {
      const href = safeLink(block.href);
      if (!href) return null;
      const link = element(preview ? 'span' : 'a', block.label, 'help-inline-link public-editorial-link');
      if (preview) link.append(' · ', previewUrl(document, href));
      else link.href = href;
      return link;
    }
    if (block.kind === 'image' && mediaId.test(block.media_id || '')) {
      const figure = element('figure', undefined, 'public-editorial-image');
      const image = element('img');
      image.src = (mediaPath || (id => '/public-pages/media/' + id))(block.media_id);
      image.alt = typeof block.alt === 'string' ? block.alt : '';
      image.loading = 'lazy';
      image.decoding = 'async';
      figure.append(image);
      if (block.caption) figure.append(element('figcaption', block.caption));
      return figure;
    }
    return null;
  }

  function renderRegion(host, blocks, options = {}) {
    for (const block of blocks) {
      const node = renderBlock(host.ownerDocument, block, options);
      if (node) host.append(options.wrap && block.kind !== 'source' ? options.wrap(node) : node);
    }
  }

  function field(content, key, fallback) {
    const value = content?.fields?.[key];
    return typeof value === 'string' ? value : fallback;
  }

  function region(content, key, baseline) {
    const value = content?.regions?.[key];
    return Array.isArray(value) ? value : baseline;
  }

  async function load(page, locale, signal) {
    const query = new URLSearchParams({page, lang: locale});
    const response = await root.fetch('/public-pages/document?' + query, {
      credentials: 'omit', cache: 'no-store', redirect: 'error', signal,
    });
    if (!response.ok) return null;
    const result = await response.json();
    if (!record(result) || result.page !== page || result.locale !== locale || !Number.isSafeInteger(result.revision) || result.revision < 0) return null;
    const {content} = result;
    if (!record(content) || !textFields(content.fields) || !record(content.regions)) return null;
    for (const blocks of Object.values(content.regions)) {
      if (!Array.isArray(blocks) || !blocks.every(block => record(block) && typeof block.id === 'string' &&
          (block.kind === 'source' ? textFields(block.fields) : ['text', 'image', 'link'].includes(block.kind)))) return null;
    }
    return content;
  }

  // Use the importer's own translations for supported files and scanned PDFs.
  function statementFacts(locale) {
    const copies = root.UladimI18n.copy('grp_483a7f1d812d', {en: {help: '', import_pdf_scanned: ''}});
    const copy = copies[locale] || copies.en;
    return [copy.help, copy.import_pdf_scanned].filter(value => value && !value.startsWith('loc_'));
  }


  // Public pages and the registration dialog use the same release facts and copy.
  const node=(tag,text,className)=>{
    const value=document.createElement(tag);
    if(text!==undefined)value.textContent=text;
    if(className)value.className=className;
    return value;
  };
  const add=(parent,...children)=>{parent.append(...children);return parent;};
  const a=(text,href)=>{const anchor=node('a',text);anchor.href=href;return anchor;};
  const block=title=>add(node('section',undefined,'help-prose'),node('h2',title));
  const sourceBlock=(id,fields)=>({id,kind:'source',fields});

// Public facts have one reviewable source. Blank operator facts keep documents
// in draft; an API public_legal object can supply the same keys at deployment.
// Do not infer legal identity, residency, retention or age rules from branding.
const LEGAL_FACTS=Object.freeze({
 version:'2026-11-13',get updated(){return globalThis.UladimI18n.text("literal_801c7f15da0a",{},"13 ноября 2026 года");},published:false,
 operatorName:'Usmonov Umar',get operatorCountry(){return globalThis.UladimI18n.text("literal_4099cf97a59c",{},"Узбекистан");},operatorPostalAddress:null,supportEmail:'support@getuladim.space',supportEmailReady:true,
 processingRegion:null,processingVerified:false,privacyLifecycleReady:false,retentionVerified:false,agePolicyEnforced:false,
 get minimumAgePolicy(){return globalThis.UladimI18n.text("literal_9664dfa6753f",{},"Самостоятельный аккаунт предназначен для пользователей от 18 лет. До появления подтверждаемого письменного согласия законного представителя не создавайте аккаунты несовершеннолетних и не добавляйте их персональные данные. Семейная роль сама по себе не подтверждает согласие родителя или опекуна.");},
 get legalBasis(){return globalThis.UladimI18n.text("literal_896df49cd3cf",{},"Необходимые данные аккаунта и ваши записи обрабатываются для предоставления запрошенных вами функций и исполнения условий использования. Отдельное согласие запрашивается там, где его требует закон. Необходимая обработка также допускается для исполнения законных обязанностей и защиты прав пользователей в пределах законодательства Узбекистана. Отзыв согласия не отменяет обработку, для которой сохраняется самостоятельное законное основание.");},
 get securityRetention(){return globalThis.UladimI18n.text("literal_fc2ba2a103ed",{},"Сведения о действиях, необходимых для защиты сервиса, могут сохраняться в виде служебного номера аккаунта, вида действия и времени — без почты, средств входа и содержимого ваших записей. Для этих сведений срок автоматического удаления пока не установлен. Текстовые пояснения сотрудников хранятся отдельно в защищённом виде: до 90 дней или до удаления связанного аккаунта, если оно наступит раньше. Обращения в поддержку не включаются в такой журнал.");},
 backupRetention:null,correspondenceRetention:null,plannedBackupDays:7,supportProviderRetentionDays:30,
 deletionGraceHours:24,get deletionPolicy(){return globalThis.UladimI18n.text("literal_21bb00dc841b",{},"После завершения удаления стираются данные входа, почта, связь с Google, устройства и сеансы, обращения внутри приложения, а также все созданные вами личные и общие записи, включая их содержимое, доступное для восстановления. Личные записи других участников сохраняются: их суммы, даты, валюты и описания не переписываются. Общие итоги могут измениться, потому что ваши записи больше не участвуют в расчётах. Для отображения операций других участников может остаться только отметка об удалённом счёте и его валюта, без вашего имени и исходного содержимого. Служебный номер удалённого аккаунта и дата удаления сохраняются для предотвращения возврата данных при восстановлении.");}
});

  function legalFacts(overrides={}){
    return Object.fromEntries(Object.keys(LEGAL_FACTS).map(key=>[
      key,overrides&&Object.hasOwn(overrides,key)?overrides[key]:LEGAL_FACTS[key]
    ]));
  }
  const legalContactAddress=facts=>typeof facts.supportEmail==='string'&&/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(facts.supportEmail)?facts.supportEmail:null;
  function legalReady(facts){
    const required=['operatorName','operatorCountry','operatorPostalAddress','supportEmail','processingRegion','minimumAgePolicy',
      'legalBasis','securityRetention','backupRetention','correspondenceRetention','deletionPolicy'];
    return facts.published===true&&required.every(key=>typeof facts[key]==='string'&&facts[key].trim())&&
      facts.supportEmailReady===true&&Boolean(legalContactAddress(facts))&&facts.processingVerified===true&&
      facts.privacyLifecycleReady===true&&facts.retentionVerified===true&&facts.agePolicyEnforced===true;
  }

 const legalSafety=()=>globalThis.UladimI18n.text("literal_38291337a9b4",{},"Не отправляйте пароли, одноразовые коды, полные банковские реквизиты, выписки или документы. Достаточно описать действие и сообщение на экране.");
 function renderDraft(host,ready){
  if(ready)return;
  const n=node('aside',undefined,'help-draft');n.setAttribute('aria-label',globalThis.UladimI18n.text("literal_2ff1580fdb74",{},"Статус документа"));
  n.append(node('strong',globalThis.UladimI18n.text("literal_d317ff657f61",{},"Редакция готовится к публикации")),node('p',globalThis.UladimI18n.text("literal_ceebb4f27c48",{},"Ниже приведён проект правил. Условия размещения данных, хранения резервных копий и доступность почтовой поддержки ещё подтверждаются. Окончательная редакция пока не опубликована.")));host.append(n);
 }
 function renderReader(host,sections,{content,embedded=false}={}){
  const layout=node('div',undefined,'help-reader'),toc=node('nav',undefined,'help-toc'),article=node('article',undefined,'help-document');
  toc.setAttribute('aria-label',globalThis.UladimI18n.text("literal_6c43a76d4cd6",{},"Содержание документа"));toc.append(node('p',globalThis.UladimI18n.text("literal_8ac5f596c28e",{},"На этой странице"),'help-kicker'));const list=node('ol');
  for(const [id,title,paragraphs] of sections){
   const section=block(title);section.id=id;
   const entry=a(title,'#'+id);
   if(embedded)entry.addEventListener('click',event=>{
    event.preventDefault();section.tabIndex=-1;section.focus({preventScroll:true});section.scrollIntoView({block:'start'});
   });
   list.append(add(node('li'),entry));
   for(const paragraph of paragraphs){
    if(Array.isArray(paragraph)){
     const [regionKey,baseline]=paragraph;
     renderRegion(section,region(content,regionKey,baseline),{source:({fields})=>node('p',fields.body)});
    }else if(paragraph)section.append(node('p',paragraph));
   }
   article.append(section);
  }
  toc.append(list);layout.append(toc,article);host.append(layout);
 }
 function renderLegal(host,path,{content,overrides,embedded=false}={}){
  const facts=legalFacts(overrides);
  const contactAddress=()=>legalContactAddress(facts);
  const contact=()=>facts.supportEmailReady===true?contactAddress():null;
  const ready=legalReady(facts);
  const pageCopy=(key,fallback)=>field(content,key,fallback);
  const sourceRegion=(container,key,baseline,source)=>renderRegion(container,region(content,key,baseline),{source});
  const related=baseline=>{
   const nav=node('nav',undefined,'help-related');
   nav.setAttribute('aria-label',globalThis.UladimI18n.text("literal_e49558f3eb38",{},"По теме"));
   sourceRegion(nav,'related',baseline,({fields})=>{
    const href=safeLink(fields.href);return href?a(fields.label,href):null;
   });
   host.append(nav);
  };
  const privacy=path==='/privacy';
  const [kicker,title,description]=[pageCopy('kicker',globalThis.UladimI18n.text("literal_185fd23dda83",{},"ДАННЫЕ И ПРАВИЛА")),pageCopy('title',privacy?globalThis.UladimI18n.text("literal_6d5c24967752",{},"Конфиденциальность"):globalThis.UladimI18n.text("literal_4b5ef4dc258e",{},"Условия использования")),pageCopy('lead',privacy?globalThis.UladimI18n.text("literal_9b5d8db27cb6",{},"Какие данные нужны ULADIM, зачем они используются и как ими управлять."):globalThis.UladimI18n.text("literal_f45c999d5948",{},"Понятные правила работы с аккаунтом, личными и общими записями."))];
  if(!embedded){
   document.title=title+' · ULADIM';host.classList.add('help-center');
   host.replaceChildren(node('div',kicker,'help-kicker'),node('h1',title),node('p',description,'help-lead'));
  }else host.append(node('p',description,'help-lead'));
  const meta=node('div',undefined,'help-document-meta');meta.append(node('span',globalThis.UladimI18n.text("literal_9d371f780de1",{},"Обновлено ")+facts.updated),node('span',globalThis.UladimI18n.text("literal_83c21cec4c45",{},"Версия ")+facts.version));
  if(!embedded){
   const print=node('button',globalThis.UladimI18n.text("literal_462e125503f6",{},"Распечатать"),'secondary');
   print.type='button';print.addEventListener('click',()=>window.print());meta.append(print);
  }
  host.append(meta);renderDraft(host,ready);
  const highlights=node('section',undefined,'help-highlights');highlights.setAttribute('aria-label',globalThis.UladimI18n.text("literal_b757623f24f4",{},"Главное"));
  sourceRegion(highlights,'highlights',privacy?[
  sourceBlock("analytics",{title:globalThis.UladimI18n.text("literal_7218fca38969",{},"Без рекламной аналитики"),body:globalThis.UladimI18n.text("literal_a46587c7f203",{},"ULADIM не использует рекламные трекеры и не продаёт ваши данные.")}),
  sourceBlock("data",{title:globalThis.UladimI18n.text("literal_b25c6a2d47d7",{},"Данные по делу"),body:globalThis.UladimI18n.text("literal_deaf390f59d4",{},"Аккаунт и ваши записи нужны для выбранных вами функций.")}),
  sourceBlock("control",{title:globalThis.UladimI18n.text("literal_e18451f23049",{},"Контроль у вас"),body:globalThis.UladimI18n.text("literal_c86d2a26dbc8",{},"Управляйте доступом, устройствами и удалением аккаунта.")})
 ]:[
  sourceBlock("free",{title:globalThis.UladimI18n.text("literal_e932af24560d",{},"Сейчас бесплатно"),body:globalThis.UladimI18n.text("literal_ce3f169b44a9",{},"Подписка и банковская карта для текущих функций не нужны.")}),
  sourceBlock("records",{title:globalThis.UladimI18n.text("literal_8dde14ed1892",{},"Ваши записи — ваши"),body:globalThis.UladimI18n.text("literal_1e5342ad93d4",{},"Добавляйте данные, которыми вправе пользоваться и делиться.")}),
  sourceBlock("finance",{title:globalThis.UladimI18n.text("literal_3b1d04aa2f19",{},"Финансы для учёта"),body:globalThis.UladimI18n.text("literal_f4a23a3b8348",{},"Приложение не проводит платежи и банковские переводы.")})
 ],({fields})=>add(node('div'),node('strong',fields.title),node('p',fields.body)));
  host.append(highlights);
  const operator=facts.operatorName?globalThis.UladimI18n.text("template_01b861a1acc8",{"arg0":(facts.operatorName),"arg1":(facts.operatorCountry?globalThis.UladimI18n.text("literal_c8f63987b51f",{},"Страна: ")+facts.operatorCountry+'.':''),"arg2":(facts.operatorPostalAddress?globalThis.UladimI18n.text("literal_91c1740adcfb",{},"Почтовый адрес: ")+facts.operatorPostalAddress+'.':'')},"Оператор сервиса: {arg0}. {arg1} {arg2}"):globalThis.UladimI18n.text("literal_b5906d66ca19",{},"Наименование и страна оператора будут добавлены в окончательную редакцию.");
  const email=contact();
  const sections=privacy?[
   ['operator',pageCopy("section.operator.title",globalThis.UladimI18n.text("literal_0e7d0a284bf5",{},"Кто отвечает за данные")),[
    operator,
    email?globalThis.UladimI18n.text("literal_a07e1492a691",{},"Вопросы о данных можно направить по адресу ")+email+'.':contactAddress()?globalThis.UladimI18n.text("literal_3195c9b215f6",{},"Адрес для вопросов о данных: ")+contactAddress()+'. Приём почты готовится к запуску. Пока действующий пользователь может создать обращение в своём аккаунте.':globalThis.UladimI18n.text("literal_90987b85de1c",{},"Публичный адрес для вопросов о данных ещё не подтверждён. Действующий пользователь может создать обращение в разделе поддержки своего аккаунта.")]],
   ['data',pageCopy("section.data.title",globalThis.UladimI18n.text("literal_b110ddb1ee17",{},"Какие данные используются")),[
    ["section.data.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_8aeaa61a861a",{},"Для облачного аккаунта нужны адрес электронной почты, подтверждение адреса и сведения о выбранном способе входа. При входе по паролю сохраняется его защищённая проверочная запись, а не открытый пароль. Для безопасности используются сведения о сеансах и подключённых устройствах.")}),
  sourceBlock("paragraph-2",{body:globalThis.UladimI18n.text("literal_61b02c0881b3",{},"Когда вы создаёте или синхронизируете записи, сервис обрабатывает их содержимое: задачи, заметки, события, счета, финансовые операции, переводы, бюджеты и другие выбранные вами данные. Не добавляйте сведения о других людях без достаточного основания.")}),
  sourceBlock("paragraph-3",{body:globalThis.UladimI18n.text("literal_f1e769c59884",{},"В общих пространствах обрабатываются состав участников, их роли, назначения и общие записи. Финансовая запись может содержать введённое вами имя контрагента, назначение или комментарий. Такие сведения также требуют бережного обращения.")}),
  sourceBlock("paragraph-4",{body:globalThis.UladimI18n.text("literal_1f67a8e502d2",{},"Сервис не предназначен для хранения биометрических и генетических материалов, медицинских документов и иных избыточных чувствительных сведений. Не добавляйте такие материалы в заметки, общие записи и обращения в поддержку.")})
 ]],
    globalThis.UladimI18n.text("literal_8270cbb104c1",{},"Если вы пишете в поддержку, обрабатываются тема обращения и сообщения, которые вы сами отправили. ")+legalSafety()]],
   ['purpose',pageCopy("section.purpose.title",globalThis.UladimI18n.text("literal_c4e977d24cd8",{},"Зачем это нужно")),[
    ["section.purpose.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_088e26657065",{},"Данные аккаунта нужны для входа, восстановления доступа и связи по вопросам безопасности. Содержимое записей используется для выбранных вами функций: хранения, планирования, отображения и синхронизации между устройствами и участниками пространства.")}),
  sourceBlock("paragraph-2",{body:globalThis.UladimI18n.text("literal_fca48b580699",{},"Служебные письма связаны с вашим действием или безопасностью аккаунта. Рекламная рассылка и реклама в приложении не используются. ULADIM не подключает рекламную аналитику, межсайтовое отслеживание и продажу персональных данных.")})
 ]],
    facts.legalBasis||globalThis.UladimI18n.text("literal_f982ec37b1d0",{},"Правовые основания обработки и особенности осуществления ваших прав будут указаны после подтверждения страны и статуса оператора.")]],
   ['sharing',pageCopy("section.sharing.title",globalThis.UladimI18n.text("literal_e0b04a87ab0b",{},"Кто может видеть записи")),[
    ["section.sharing.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_30c33ac81404",{},"Личные и общие пространства разделены. Другие участники получают доступ к общим данным в пределах своей роли и настроек записи. Проверьте пространство и доступ перед сохранением личной информации.")}),
  sourceBlock("paragraph-2",{body:globalThis.UladimI18n.text("literal_fc0882d81d50",{},"Сотрудники поддержки получают сообщения, которые вы отправили в обращении. Обычная панель поддержки не предоставляет им просмотр личных задач, заметок и финансов. Для эксплуатации сервиса доступ к инфраструктуре имеют уполномоченные лица в пределах своих обязанностей.")}),
  sourceBlock("paragraph-3",{body:globalThis.UladimI18n.text("literal_387f6d32dfeb",{},"Данные могут передаваться по законному требованию в случаях и объёме, предусмотренных применимым правом. Мы не обещаем абсолютную недоступность данных при обстоятельствах, когда закон требует их раскрытия.")})
 ]]]],
   ['providers',pageCopy("section.providers.title",globalThis.UladimI18n.text("literal_ce609ca44fd1",{},"Сервисы, которые помогают работе")),[
    ["section.providers.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_7261c0e0577a",{},"Для размещения сервиса используется инфраструктура Hostinger. Служебные письма отправляются через Resend. Эти поставщики обрабатывают данные, необходимые для своей услуги. Почтовая переписка с поддержкой хранится отдельно от обращений внутри приложения.")})
 ]],
    facts.correspondenceRetention||globalThis.UladimI18n.text("literal_0c44ddf4b4a8",{},"Стандартный срок хранения писем у поставщика почтовой поддержки — ")+facts.supportProviderRetentionDays+globalThis.UladimI18n.text("literal_7a4ce88671d7",{}," дней. Удаление аккаунта само по себе не удаляет отправленные отдельно письма и копии у почтовых поставщиков. Порядок очистки этой переписки будет указан после подтверждения работы почтовой поддержки."),
    ["section.providers.prose2",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_f6ca8542e1e7",{},"Вход через Google используется только по вашему выбору. Запрашиваются подтверждение личности и адрес электронной почты. Доступ к вашим контактам, Google Drive, заметкам и календарям этот вход не предоставляет. Подключение Google само по себе не импортирует записи.")})
 ]],
    facts.processingRegion?globalThis.UladimI18n.text("literal_76e04ebc81df",{},"Место обработки и международная передача: ")+facts.processingRegion:globalThis.UladimI18n.text("literal_6b09fa0c6ad2",{},"Регион размещения данных, условия международной передачи и сведения о поставщиках будут уточнены в окончательной редакции.")]],
   ['device',pageCopy("section.device.title",globalThis.UladimI18n.text("literal_86ba4af72f09",{},"Что остаётся на устройстве")),[
    ["section.device.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_8c868b764a2f",{},"Браузер использует необходимый файл cookie для сохранения входа. На устройстве также сохраняются выбранные язык, тема и другие настройки интерфейса. Файлы интерфейса могут сохраняться для его загрузки. Рекламные cookie не используются.")}),
  sourceBlock("paragraph-2",{body:globalThis.UladimI18n.text("literal_843de3ff70b3",{},"Локальные записи Android хранятся на устройстве. Сам вход в аккаунт не означает автоматическую загрузку всех локальных данных. Облачная обработка начинается для записей, которые вы создаёте в веб-приложении или явно синхронизируете.")}),
  sourceBlock("paragraph-3",{body:globalThis.UladimI18n.text("literal_2431c67bafb4",{},"Файлы импорта обрабатываются на устройстве. После проверки и подтверждения в облако отправляются выбранные записи. Этот инструмент не загружает исходный файл выписки целиком.")})
 ]]]],
   ['retention',pageCopy("section.retention.title",globalThis.UladimI18n.text("literal_9875bf9df1a0",{},"Сроки хранения и удаление")),[
    ["section.retention.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_5c0b61da977c",{},"Данные действующего аккаунта используются, пока нужны для предоставления выбранных вами функций. Удалить отдельные записи и запросить удаление аккаунта можно в приложении.")})
 ]],
    globalThis.UladimI18n.text("literal_4d3e526f8ded",{"arg0":(facts.deletionGraceHours)},"Запрос удаления аккаунта можно отменить в течение {arg0} часов, до указанного времени. После этого вход блокируется и начинается удаление; завершение может занять время. Удаление облачного аккаунта не стирает сохранённые на ваших устройствах копии."),
    facts.deletionPolicy||globalThis.UladimI18n.text("literal_dec5642ebc21",{},"Точный объём удаления личных данных, порядок обращения с общими записями и действия при исключительных обстоятельствах будут зафиксированы после проверки обновлённого процесса удаления."),
    facts.backupRetention?globalThis.UladimI18n.text("literal_f1d8e8b81538",{},"Резервные копии: ")+facts.backupRetention:globalThis.UladimI18n.text("literal_ac2886695e9f",{},"Срок хранения резервных копий и порядок исключения удалённых данных при восстановлении ещё уточняются. До подтверждения этих условий мы не обещаем мгновенное исчезновение данных из всех копий."),
    facts.securityRetention?globalThis.UladimI18n.text("literal_5865973630aa",{},"Данные безопасности: ")+facts.securityRetention:globalThis.UladimI18n.text("literal_e5fa14b1d1e3",{},"Состав и сроки хранения необходимых сведений безопасности будут указаны отдельно. Они не используются для рекламного профилирования.")]],
   ['rights',pageCopy("section.rights.title",globalThis.UladimI18n.text("literal_eac9b6769e9c",{},"Как управлять своими данными")),[
    ["section.rights.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_82ae4d3e8279",{},"В профиле можно изменить доступные сведения аккаунта, проверить устройства, отозвать доступ, настроить защиту и запросить удаление. Экспортируйте нужные записи и проверьте созданный файл перед удалением.")}),
  sourceBlock("paragraph-2",{body:globalThis.UladimI18n.text("literal_e5b2b5155e90",{},"Если нужно получить сведения об обработке, исправить данные, сообщить об ошибке или обратиться по поводу прав другого человека, используйте поддержку. Для защиты аккаунта может потребоваться подтвердить, что запрос относится к вам. Не передавайте пароль или одноразовый код сотруднику поддержки.")}),
  sourceBlock("paragraph-3",{body:globalThis.UladimI18n.text("literal_64059f70ea74",{},"Право на обращение в компетентный орган и другие предусмотренные законом права сохраняются. Срок ответа и применимые процедуры зависят от подтверждённой юрисдикции оператора.")})
 ]]]],
   ['children',pageCopy("section.children.title",globalThis.UladimI18n.text("literal_11a600f8ecf0",{},"Семейные пространства и возраст")),[
    facts.minimumAgePolicy||globalThis.UladimI18n.text("literal_9fc7af3a547a",{},"Возрастные условия и порядок участия несовершеннолетних должны быть утверждены оператором до окончательной публикации. Наличие детской роли в семейном пространстве само по себе не заменяет согласие или участие законного представителя, если оно требуется законом."),
    ["section.children.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_59f141a492d1",{},"Участник, добавляющий данные другого человека, должен иметь право на такое действие. Не размещайте в общих записях избыточные сведения о детях и других членах семьи.")})
 ]]]],
   ['changes',pageCopy("section.changes.title",globalThis.UladimI18n.text("literal_cd65a8c51047",{},"Изменения политики")),[
    ["section.changes.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_850151f3ca93",{},"Дата и версия указаны в начале страницы. При изменении состава обработки или существенных условий новая редакция должна описывать эти изменения понятным языком. Согласие запрашивается отдельно там, где оно требуется законом.")})
 ]]]]
  ]:[
   ['operator',pageCopy("section.operator.title",globalThis.UladimI18n.text("literal_d26f9e70635e",{},"О сервисе и операторе")),[
    operator,
    ["section.operator.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_7d1e02d74658",{},"ULADIM помогает вести задачи, заметки, календарь, личный финансовый учёт и общие семейные дела. Текущие функции предоставляются бесплатно.")})
 ]],
    ready?globalThis.UladimI18n.text("literal_3fc9ccab6147",{},"Настоящая редакция описывает условия использования сервиса. Дата и версия указаны в начале страницы."):globalThis.UladimI18n.text("literal_13980ad0e528",{},"Окончательная публичная редакция условий будет действовать после заполнения и подтверждения сведений оператора.")]],
   ['account',pageCopy("section.account.title",globalThis.UladimI18n.text("literal_2b7dc80f13f1",{},"Аккаунт и безопасность")),[
    ["section.account.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_a6b832042a7a",{},"Указывайте доступную вам электронную почту и подтверждайте её. Берегите пароль, коды подтверждения и резервные коды. Не передавайте аккаунт другому человеку. Если устройство потеряно, отзовите его доступ из профиля.")}),
  sourceBlock("paragraph-2",{body:globalThis.UladimI18n.text("literal_4053c16afa84",{},"Используйте только аккаунты и пространства, к которым у вас есть право доступа. Не пытайтесь обходить защиту, читать чужие записи, мешать работе сервиса или распространять через него незаконный и вредоносный контент.")})
 ]]]],
   ['records',pageCopy("section.records.title",globalThis.UladimI18n.text("literal_e22dc5d4d5b2",{},"Ваши записи и общие пространства")),[
    ["section.records.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_3dcd9109071d",{},"Вы сохраняете права на собственное содержимое. Размещая запись, вы разрешаете обработку, необходимую для выбранных вами функций и настроек доступа. Это не передаёт сервису право продавать ваши записи.")}),
  sourceBlock("paragraph-2",{body:globalThis.UladimI18n.text("literal_9f670d6554d2",{},"Перед добавлением данных другого человека убедитесь, что вправе это сделать. Выбирайте пространство и участников осознанно. Изменение общих записей может повлиять на других участников; проверяйте последствия перед подтверждением.")})
 ]]]],
   ['availability',pageCopy("section.availability.title",globalThis.UladimI18n.text("literal_65920b5d54ed",{},"Сохранение, синхронизация и доступность")),[
    ["section.availability.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_85a31ac3d53d",{},"Для сохранения и просмотра облачных записей нужно соединение. Локальные функции Android могут работать отдельно от облака. Если соединение пропало во время сохранения, проверьте состояние записи перед повторным вводом.")}),
  sourceBlock("paragraph-2",{body:globalThis.UladimI18n.text("literal_bf01091cca8f",{},"Технические работы и сбои могут временно ограничивать доступ. Для важных записей сохраняйте собственную копию. Возможность восстановления зависит от доступных данных и срока хранения; поддержка не обещает восстановить любую удалённую запись.")})
 ]]]],
   ['finance',pageCopy("section.finance.title",globalThis.UladimI18n.text("literal_70ed37ca6907",{},"Финансовый учёт")),[
    ["section.finance.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_27224901eec4",{},"ULADIM предназначен для записи и анализа введённых вами данных. Создание перевода в приложении не переводит деньги, не подключает банковский счёт и не выполняет платёж. Приложение не оказывает банковские, кредитные, брокерские или инвестиционные услуги.")}),
  sourceBlock("paragraph-2",{body:globalThis.UladimI18n.text("literal_defe84c751b5",{},"Проверяйте исходные суммы, валюты и импорт перед сохранением. Финансовые результаты зависят от полноты и правильности введённых записей. Суммы в разных валютах не следует складывать без выбранного вами способа пересчёта.")})
 ]]]],
   ['plans',pageCopy("section.plans.title",globalThis.UladimI18n.text("literal_f03459015fb8",{},"Бесплатный доступ и будущие подписки")),[
    ["section.plans.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_0950c4130218",{},"Все текущие функции доступны бесплатно. Банковская карта и оформление подписки не требуются. Отображаемый уровень доступа сам по себе не означает покупку или согласие на списания.")}),
  sourceBlock("paragraph-2",{body:globalThis.UladimI18n.text("literal_b982908ebe6b",{},"Plus готовится как будущий вариант доступа. Его окончательные функции, цена, срок и условия продления пока не опубликованы. Возможности с искусственным интеллектом относятся к более поздним планам и сейчас недоступны.")}),
  sourceBlock("paragraph-3",{body:globalThis.UladimI18n.text("literal_bb2a70232952",{},"До появления платной услуги её условия должны отдельно сообщать полную цену, период, правила продления, отмены, восстановления покупки и возврата. Новые платные условия не создают согласие на оплату автоматически.")})
 ]]]],
   ['refunds',pageCopy("section.refunds.title",globalThis.UladimI18n.text("literal_66ac80bd2d68",{},"Отмена и возвраты")),[
    ["section.refunds.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_70c948fae8c0",{},"Сейчас реальные покупки и списания в ULADIM отключены, поэтому платная подписка здесь не оформляется. Если вы заметили незнакомое списание с похожим названием, проверьте получателя и обратитесь в банк или площадку, где оно было совершено.")}),
  sourceBlock("paragraph-2",{body:globalThis.UladimI18n.text("literal_e4da3c6f3442",{},"Если платные услуги будут запущены, способ управления и возврата будет зависеть от места покупки и применимого закона. Для каждого способа оплаты понадобятся опубликованные правила и доступная поддержка. Эти условия не ограничивают обязательные права потребителя.")})
 ]]]],
   ['ending',pageCopy("section.ending.title",globalThis.UladimI18n.text("literal_25672d9828a1",{},"Прекращение доступа и удаление")),[
    ["section.ending.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_ea67f4f4f096",{},"Вы можете перестать пользоваться сервисом и запросить удаление аккаунта. Облачное удаление и очистка данных на вашем устройстве выполняются отдельно. Перед удалением сохраните нужные записи и проверьте общие пространства.")}),
  sourceBlock("paragraph-2",{body:globalThis.UladimI18n.text("literal_28dc3c660e18",{},"Доступ может быть ограничен для защиты пользователей и сервиса при нарушении правил или выявлении угрозы. Причина и доступный способ обращения должны сообщаться в пределах, допустимых законом и требованиями безопасности. Порядок удаления описан на отдельной странице.")})
 ]]]],
   ['age',pageCopy("section.age.title",globalThis.UladimI18n.text("literal_bafbb28e450a",{},"Семья и возраст")),[
    facts.minimumAgePolicy||globalThis.UladimI18n.text("literal_12a278dea57e",{},"Условия участия несовершеннолетних и законного представительства будут указаны после утверждения оператором. Не следует считать, что семейная роль автоматически подтверждает право использовать сервис в любом возрасте.")]],
   ['law',pageCopy("section.law.title",globalThis.UladimI18n.text("literal_e26a688464ce",{},"Ответственность и обращения")),[
    ["section.law.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_b526fc5062e5",{},"Обязательные права, предоставленные вам применимым законом, сохраняются. Эти условия не исключают ответственность, которую нельзя исключить по закону.")})
 ]],
    ready?globalThis.UladimI18n.text("literal_74671df00ce9",{},"Споры рассматриваются в порядке, предусмотренном применимым законом, с сохранением обязательных прав потребителя. Сведения об операторе и контакт для обращения указаны выше. Для начала можно описать вопрос в поддержке."):globalThis.UladimI18n.text("literal_b1818ce4f484",{},"Применяется законодательство Республики Узбекистан с сохранением обязательных прав, которые предоставляет вам применимый закон. Сначала можно направить обращение оператору. Подсудность и порядок рассмотрения спора определяются законом; эти условия не отменяют право обратиться в компетентный орган или суд.")]],
   ['changes',pageCopy("section.changes.title",globalThis.UladimI18n.text("literal_4fef4a5eb736",{},"Обновления условий")),[
    ["section.changes.prose",[
  sourceBlock("paragraph-1",{body:globalThis.UladimI18n.text("literal_eb933a03c94e",{},"Дата и версия находятся в начале страницы. Существенные изменения публикуются в новой редакции. Появление новых платных возможностей требует отдельного понятного предложения и вашего согласия там, где оно необходимо.")})
 ]]]]
  ];
  renderReader(host,sections,{content,embedded});
  if(embedded){
   for(const anchor of host.querySelectorAll('a:not([href^="#"])')){anchor.target='_blank';anchor.rel='noopener noreferrer';}
   return;
  }
  if(privacy)related([
  sourceBlock("terms",{label:globalThis.UladimI18n.text("literal_4b5ef4dc258e",{},"Условия использования"),href:"/terms"}),
  sourceBlock("deletion",{label:globalThis.UladimI18n.text("literal_10d87746ac09",{},"Удаление аккаунта"),href:"/delete-account"}),
  sourceBlock("support",{label:globalThis.UladimI18n.text("literal_f0012086d52e",{},"Поддержка"),href:"/support"})
 ]);else related([
  sourceBlock("privacy",{label:globalThis.UladimI18n.text("literal_6d5c24967752",{},"Конфиденциальность"),href:"/privacy"}),
  sourceBlock("deletion",{label:globalThis.UladimI18n.text("literal_10d87746ac09",{},"Удаление аккаунта"),href:"/delete-account"}),
  sourceBlock("support",{label:globalThis.UladimI18n.text("literal_f0012086d52e",{},"Поддержка"),href:"/support"})
 ]);
 }

  root.UladimPublicPages = {safeLink, previewUrl, renderBlock, renderRegion, field, region, load, statementFacts,
    legalFacts, legalContactAddress, legalSafety, renderReader, renderLegal};
})(globalThis);
