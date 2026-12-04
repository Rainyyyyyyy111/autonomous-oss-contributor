'use strict';
const paths = {
  overview:'<path d="M4 20V12h4v8M10 20V4h4v16M16 20v-6h4v6"/>',
  tasks:'<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 7h6M9 11h6M9 15h3"/>',
  feedback:'<path d="M4 4h16v13H9l-5 4zM8 9l2 2 5-5"/>',
  settings:'<path d="m9 3 1 3h4l1-3 3 2-1 3 2 3h3v4h-3l-2 3 1 3-3 1-1-3h-4l-1 3-3-1 1-3-2-3H2v-4h3l2-3-1-3z"/><circle cx="12" cy="12" r="3"/>',
  external:'<path d="M14 3h7v7M21 3l-9 9M10 5H4v15h15v-6"/>', folder:'<path d="M3 5h7l2 3h9v12H3z"/>',
  refresh:'<path d="M20 8a8 8 0 1 0 0 9M20 3v5h-5"/>',pause:'<path d="M8 5v14M16 5v14"/>',
  play:'<path d="m8 4 12 8-12 8z"/>',search:'<circle cx="10" cy="10" r="6"/><path d="m15 15 5 5"/>',
  code:'<path d="m8 6-6 6 6 6m8-12 6 6-6 6m-3-15-2 18"/>',
  branch:'<circle cx="6" cy="5" r="3"/><circle cx="6" cy="19" r="3"/><circle cx="18" cy="5" r="3"/><path d="M6 8v8m0-4h6c6 0 6-4 6-4"/>',
  clock:'<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',bell:'<path d="M5 17h14l-2-4V8a5 5 0 0 0-10 0v5zM10 21h4"/>',
  check:'<circle cx="12" cy="12" r="9"/><path d="m7 12 3 3 7-7"/>',
  alert:'<circle cx="12" cy="12" r="9"/><path d="M12 7v6m0 4h.01"/>',
  chevron:'<path d="m9 5 7 7-7 7"/>',close:'<path d="m6 6 12 12M6 18 18 6"/>',
  repo:'<path d="M9 19c-4 1-4-2-6-2m12 5v-4c0-1-.5-2-1-2 4 0 7-2 7-6 0-2-1-3-2-4 0-1 0-3-1-4-2 0-3 1-4 1-2-1-4-1-6 0-1 0-2-1-4-1-1 1-1 3-1 4-1 1-2 2-2 4 0 4 3 6 7 6-.5 0-1 1-1 2v4"/>',
  help:'<circle cx="12" cy="12" r="9"/><path d="M9 8a3 3 0 1 1 5 2c-2 1-2 2-2 3m0 4h.01"/>',copy:'<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M16 8V3H3v13h5"/>'
};
const icon = name => `<svg viewBox="0 0 24 24" aria-hidden="true">${paths[name] || paths.tasks}</svg>`;
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const titles = {overview:'运行概览',tasks:'任务与贡献',feedback:'反馈与经验',settings:'设置与接入',help:'帮助与文档'};
const labels = {
  queued:['等待评估','gray'],running:['修复中','blue'],revising:['修订中','blue'],desktop_pending:['准备修复','blue'],desktop_running:['修复中','blue'],desktop_validating:['独立验证','blue'],validated:['准备发布','blue'],publishing:['发布核对','blue'],open:['等待反馈','amber'],merged:['已合并','green'],closed:['已关闭','gray'],stopped:['已停止','gray'],skipped:['已跳过','gray'],failed:['未完成','red'],needs_attention:['需要关注','amber']
};
const categories = {description:'贡献说明',quality_concern:'质量反馈',code_or_test_request:'代码或测试请求',description_quality:'说明质量',code_quality:'代码质量',ci_failure:'持续集成',policy:'贡献规则',stop_request:'停止请求',unclassified:'待分析',positive:'正向反馈'};
const lessons={description:'检查贡献说明是否简洁，是否有补丁和验证结果作为依据。',description_quality:'检查贡献说明是否简洁，是否有补丁和验证结果作为依据。',quality_concern:'维护者提出质量反馈；应先核对证据，不推断某一处代码必然有错。',ci_failure:'核对当前版本的持续集成证据，区分代码问题、环境问题和权限问题。',code_or_test_request:'维护者提出代码或测试修改请求，需要保留回归测试并独立验证。',stop_request:'尊重维护者的停止要求，不恢复已停止任务或重复提交。',unclassified:'反馈目标尚不明确，需要先核对原始证据。',positive:'正向反馈不代表经验已经过独立验证。'};
let data, page='overview', query='', filter='all', timer;
let token = new URLSearchParams(location.hash.slice(1)).get('token');
if(token) { sessionStorage.setItem('oss-ui-token',token); history.replaceState(null,'','#overview'); }
token ||= sessionStorage.getItem('oss-ui-token') || '';
const dialog=document.querySelector('#dialog'), main=document.querySelector('main');
function toast(message) { const el=document.querySelector('#toast'); el.textContent=message; el.classList.add('show'); clearTimeout(timer); timer=setTimeout(()=>el.classList.remove('show'),5000); }
async function api(path, body) {
  const response=await fetch(path,{method:body?'POST':'GET',headers:{'X-UI-Token':token,...(body?{'Content-Type':'application/json'}:{})},...(body?{body:JSON.stringify(body)}:{})});
  const value=await response.json(); if(!response.ok) throw new Error(value.error || '本地请求未完成'); return value;
}
function fillIcons(root=document) { root.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=icon(el.dataset.icon)); }
function navigate(next) { page=titles[next]?next:'overview'; location.hash=page; render(); }
function button(text, attrs='', type='') { return `<button class="button ${type}" ${attrs}>${text}</button>`; }
function title(heading, description) { return `<div class="page-title"><div><h1>${heading}</h1><p>${description}</p></div>${button(icon('refresh')+'刷新','data-action="refresh"')}</div>`; }
function empty(heading, description, action='') { return `<div class="empty">${icon('tasks')}<h3>${heading}</h3><p>${description}</p>${action}</div>`; }
function statusLabel(task) { const [label,color]=labels[task.status] || ['未知状态','gray']; return `<span class="pill ${color}">${label}</span>`; }
function verification(task) { return `<span class="check ${task.verified?'':'pending'}">${icon(task.verified?'check':'clock')}${task.verified?'验证通过':'尚未通过'}</span>`; }
function taskTable(tasks) {
  if(!tasks.length) return empty('还没有匹配的任务','助手开始运行后，任务进度和验证结果会显示在这里。',button('查看接入说明','data-page="settings"','outline'));
  return `<div class="table-wrap"><table><thead><tr><th>任务</th><th>当前进度</th><th>验证</th><th><span class="sr-only">操作</span></th></tr></thead><tbody>${tasks.map(t=>`<tr><td><button class="repo-cell task-open" data-task="${t.id}">${icon('repo')}<div>${data.demo?'示例仓库 · ':''}${esc(t.repo)}<small>#${esc(t.issue)}　${esc(t.title)}</small></div></button></td><td>${statusLabel(t)}<small>${t.status==='open'?'已提交 PR · 等待维护者回复':t.status==='merged'?'贡献已合并':t.status.includes('running')?'生成修复方案并进行本地测试':'查看详情了解进展'}</small></td><td>${verification(t)}</td><td><button class="text-button" data-task="${t.id}">查看详情 ${icon('chevron')}</button></td></tr>`).join('')}</tbody></table></div>`;
}
function statusCopy() {
  if(data.paused) return ['助手已暂停','新工作与发布已暂停；活动聊天仍需协调器确认停止。',-1];
  if(!data.configured) return ['先连接你的工作空间','完成一次设置后，由 Codex 协调器按授权范围自动跟进。',-1];
  if(data.jobs.length) return [data.jobs.some(j=>j.state==='cancelling')?'正在等待确认停止':'助手正在工作','已验证的任务才会进入发布流程。',data.tasks.some(t=>t.status==='desktop_validating')?2:1];
  const u=data.usage,l=data.limits;
  if(u.publications>=l.prs_per_day || (!l.unlimited_capacity && (u.attempts>=l.attempts_per_day || u.model_seconds>=l.model_seconds_per_day))) return ['今日额度已用完','到达额度后保留现有任务，等待下一次额度重置。',-1];
  return ['就绪，等待协调器','页面展示本地记录；自动运行由已接入的 Codex 协调器负责。',-1];
}
function quota(label,value,max,unit) { return `<div class="quota"><div><span>${label}</span><strong>${Math.round(value*10)/10} / ${max} ${unit}</strong></div><progress aria-label="${label}" value="${Math.min(value,max)}" max="${max}"></progress></div>`; }
function overview() {
  const [heading,desc,active]=statusCopy(), attention=data.notices.length+data.tasks.filter(t=>t.status==='needs_attention').length;
  const u=data.usage,l=data.limits;
  const steps=[['search','发现问题','收集与筛选可能的问题'],['code','分析与修复','理解问题并生成修复方案'],['tasks','独立验证','运行测试并验证修复结果'],['branch','提交贡献','创建 PR 并完善说明'],['feedback','等待反馈','关注评审意见并继续跟进']];
  return title('让每一次贡献，都有迹可循。','查看运行进度、验证结果和需要你关注的事。')+
  `<section class="status-panel" aria-label="助手状态"><div class="status-top"><div class="status-ring" aria-hidden="true"></div><div><h2>${heading}</h2><p>${desc}</p></div>${data.configured&&data.state_exists?button(icon(data.paused?'play':'pause')+(data.paused?'恢复助手':'暂停助手'),'data-action="control"','outline'):button('开始接入','data-page="settings"','primary')}</div><div class="pipeline">${steps.map(([i,name,d],n)=>`<div class="step ${active===n?'active':''}"><div class="step-icon">${icon(i)}</div><strong>${name}</strong><small>${d}</small></div>`).join('')}</div></section>`+
  `<section class="metrics" aria-label="今日额度">${[['tasks','今日尝试',`${u.attempts} / ${l.unlimited_capacity ? "∞" : l.attempts_per_day}`,''],['branch','今日贡献',`${u.publications} / ${l.prs_per_day}`,''],['clock','模型时间',`${Math.round(u.model_seconds/60)} / ${l.unlimited_capacity ? "∞" : Math.round(l.model_seconds_per_day/60)} <small>分钟</small>`,''],['bell','待关注',`${attention} <small>项</small>`,'attention']].map(([i,label,value,cls])=>`<div class="metric ${cls}">${icon(i)}<div><label>${label}</label><strong>${value}</strong></div></div>`).join('')}</section>`+
  `<div class="overview-grid"><section class="panel"><div class="panel-head"><h2>近期任务</h2><button class="text-button" data-page="tasks">查看全部 ${icon('chevron')}</button></div>${taskTable(data.tasks.slice(0,3))}</section><div class="side-panels"><section class="panel"><h2>需要你关注</h2>${attention||!data.configured?`<div class="notice">${icon('alert')}<div><h3>${esc(data.notices[0]?.reason || (!data.configured?'首次接入待完成':'有任务需要关注'))}</h3><p>${data.demo?'当前为合成演示数据。实际运行前请完成一次接入设置。':!data.configured?'添加授权仓库，并把接入说明交给 Codex。':'查看本地记录与接入说明，确认需要处理的事项。'}</p>${button('查看接入说明','data-page="settings"','outline')}</div></div>`:'<p class="muted small">目前没有新的待办事项。持续集成与反馈以实际观察为准。</p>'}</section><section class="panel"><h2>今日额度</h2>${quota('模型墙钟预留',u.model_seconds/60,l.model_seconds_per_day/60,'分钟')}${quota('任务尝试',u.attempts,l.attempts_per_day,'次')}<p class="muted small" title="${esc(data.reset_at)}">每日额度按配置时区在 00:00 重置。</p></section></div></div>`;
}
function tasksPage() { return title('任务与贡献','每个任务的进展、独立验证和贡献结果。')+`<div class="filters"><input type="search" id="search" placeholder="搜索仓库、问题编号或标题" aria-label="搜索任务" value="${esc(query)}"><select id="filter" aria-label="筛选任务状态"><option value="all">全部状态</option><option value="active">正在进行</option><option value="attention">需要关注</option><option value="done">已结束</option></select></div><section class="panel" id="task-results">${filteredTable()}</section>`; }
function filteredTable() { return taskTable(data.tasks.filter(t=>(`${t.repo} #${t.issue} ${t.issue} ${t.title}`.toLowerCase().includes(query.toLowerCase()))&&(filter==='all'||filter==='active'&&['queued','running','revising','desktop_pending','desktop_running','desktop_validating','validated','publishing','open'].includes(t.status)||filter==='attention'&&['needs_attention','failed'].includes(t.status)||filter==='done'&&['merged','closed','stopped','skipped'].includes(t.status)))); }
function feedbackPage() {
  const state={active:'当前有效',expired:'已到期',superseded:'已被新版覆盖',invalidated:'已失效'};
  return title('反馈与经验','保留反馈的来源与有效期，为下一次贡献提供参考。')+`<section class="panel"><h2>反馈记录 <span class="muted small">${data.feedback.length} 条</span></h2><p class="muted small">经验是待验证的参考，不会扩大权限或替代当前测试。已过期和被覆盖的记录不进入后续上下文。</p>${data.feedback.length?data.feedback.map(r=>`<article class="feedback-row"><h3>${esc(r.repo)} · 任务 #${r.task}<span class="pill ${r.status==='active'?'green':'gray'}">${esc(state[r.status]||r.status)}</span></h3><p>${r.categories.map(c=>esc(categories[c]||c)).join(' · ')}</p>${r.categories.map(c=>`<p>${esc(lessons[c]||'结合当前反馈核对，经验仍需验证。')}</p>`).join('')}<details><summary class='small'>查看原始分析</summary>${r.analysis.map(a=>`<p>${esc(a.hypothesis)}</p>`).join('')}</details><small>到期 ${new Date(r.expires_at*1000).toLocaleDateString('zh-CN')} · ${r.addressed?'已在本地处理':'尚未在本地处理'}；不等同于维护者认可。</small></article>`).join(''):empty('还没有反馈经验','观察到维护者反馈后，这里会展示范围内的经验与有效状态。')}</section>`;
}
function guide() { return `<div class="guide-list"><div class="guide-item"><span class="guide-number">1</span><div><h3>准备本地环境</h3><p>安装并登录 Codex 与 GitHub CLI，启动 Docker。目标代码继续在隔离容器里运行。</p></div></div><div class="guide-item"><span class="guide-number">2</span><div><h3>配置一次，明确授权</h3><p>添加自己有权贡献的仓库，阅读贡献规则并设置每日额度。</p></div></div><div class="guide-item"><span class="guide-number">3</span><div><h3>在 Codex 中接入自动运行</h3><p>将下方说明发送给 Codex。协调器会按现有技能完成检查与接入；打开网页本身不会启动修复。</p>${button(icon('copy')+'复制接入说明','data-action="copy"','outline')}</div></div></div>`; }
function settingsPage() {
  const l=data.limits;
  return title('设置与接入','从第一次配置到日常查看，都有清晰的下一步。')+`<div class="onboarding-grid"><section class="panel">${!data.configured?`<h2>创建你的第一个工作空间</h2><p class="muted small">只创建当前指定位置的新配置，不覆盖已有设置。所有执行命令仍在 Docker 内运行。</p><form id="setup-form"><label class="field">授权仓库<input name="repository" placeholder="owner/repository" required pattern="[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"><small>使用仓库名称，不填写访问令牌或私钥。</small></label><div class="form-grid"><label class="field">每日尝试上限<input name="attempts" type="number" min="1" max="100" value="3" required></label><label class="field">每日发布上限<input name="publications" type="number" min="1" max="20" value="1" required></label><label class="field">每日模型分钟<input name="minutes" type="number" min="1" value="120" required></label></div><details><summary>仓库命令（按项目说明确认）</summary><p class="muted small">每行一条命令，按参数解析，不经过宿主 shell。默认适用于带 test 依赖的 Python 项目。</p><label class="field">安装依赖<textarea name="install" rows="2">python -m pip install -e .[test]</textarea></label><label class="field">测试命令<textarea name="tests" rows="2" required>python -m pytest -q</textarea></label></details><label class="check-label"><input name="reviewed" type="checkbox" required><span>我已阅读该仓库的贡献规则，并授权助手在该仓库和上述额度内自动寻找、修复、验证和发布贡献。需要 CLA 时会先完成。</span></label><div id="form-error" role="alert"></div>${button('检查并创建配置','type="submit"','primary')}</form>`:`<h2>当前工作空间</h2><div class="info-row"><div><strong>配置位置</strong><p>原有高级设置继续由同一份配置管理。</p></div><code>${esc(data.config_path)}</code></div><div class="info-row"><div><strong>运行范围</strong><p>${data.scope.mode==='monitor'?'仅跟进已固定的贡献，不发现新问题':'按已授权仓库运行'}</p></div><span class="pill blue">${data.scope.mode==='monitor'?'固定跟进':'授权仓库'}</span></div><div class="info-row"><strong>仓库白名单</strong><code>${esc(data.repositories.join('\n')||'尚未授权任何仓库')}</code></div><div class="info-row"><strong>每日额度</strong><span class="small">尝试 ${l.unlimited_capacity ? "∞" : l.attempts_per_day} 次 · 发布 ${l.prs_per_day} 次 · ${l.unlimited_capacity ? "∞" : l.model_seconds_per_day/60} 分钟</span></div><p class="muted small">已有配置不会被界面覆盖；修改高级参数后刷新即可。暂停/恢复不会清零额度、释放未确认停止的聊天或重开终态任务。</p>`}</section><section class="panel"><h2>接入只需三步</h2>${guide()}</section></div>`;
}
function helpPage() { return title('帮助与文档','保留自动化的能力，把需要理解的事说清楚。')+`<section class="panel section-stack"><div><h2>这个页面会启动自动贡献吗？</h2><p class="muted">不会。界面连接现有本地状态；首次创建配置后，将接入说明交给 Codex 协调器，按现有流程配置一次后自主运行。</p></div><div><h2>暂停与恢复有什么区别？</h2><p class="muted">暂停会阻止新工作和发布，并请求协调器停止活动聊天。恢复只恢复调度许可；取消、停止确认、额度和失败限制仍然保留。</p></div><div><h2>“验证通过”表示什么？</h2><p class="muted">它来自控制器已有的独立本地验证报告，不代表远端持续集成通过或维护者会接受贡献。未观察到的费用和用量保持未知。</p></div><div><h2>原有命令行继续可用</h2><pre>oss-contributor status\noss-contributor desktop status\noss-contributor dashboard\noss-contributor --help</pre><p class="muted small">使用自定义工作空间时，按原来的方式附加 --config 路径。界面不安装后台服务、不改运行范围、不自动推送。</p></div>${button('查看接入设置','data-page="settings"','outline')}</section>`; }
function render() {
  if(!data) return;
  document.querySelector('#breadcrumb').textContent=titles[page];
  document.querySelector('nav').innerHTML=Object.entries(titles).filter(([key])=>key!=='help').map(([key,label])=>`<button data-page="${key}" ${key===page?'aria-current="page"':''} class="${key===page?'active':''}">${icon(key)}${label}</button>`).join('');
  document.querySelector('#mode').textContent=data.demo?'演示数据':'我的工作空间';
  document.querySelector('#connection').textContent=data.demo?'本地演示已连接':'本地状态可读';
  document.querySelector('.dot').classList.remove('bad');
  main.innerHTML=({overview,tasks:tasksPage,feedback:feedbackPage,settings:settingsPage,help:helpPage}[page])();
  document.querySelector('#updated').textContent=`更新于 ${new Date(data.generated_at).toLocaleTimeString('zh-CN')}`;
  if(page==='tasks') document.querySelector('#filter').value=filter;
}
async function refresh(manual=false) {
  try { data=await api('/api/state'); if(manual||(!dialog.open&&!['INPUT','TEXTAREA','SELECT'].includes(document.activeElement.tagName)&&page!=='settings')) render(); if(!main.querySelector('h1')) render(); if(manual) toast('本地状态已刷新'); }
  catch(error) { document.querySelector('#connection').textContent='本地连接中断'; document.querySelector('.dot').classList.add('bad'); if(!data) main.innerHTML=`<section class="error-panel"><h1>暂时无法读取本地状态</h1><p>${esc(error.message)}</p><p>请保持本地界面服务运行。若配置版本尚未迁移，请先通过原 CLI 检查；页面不会自动迁移状态库。</p>${button('重新连接','data-action="refresh"','outline')}</section>`; else if(manual) toast(error.message); }
}
function openDialog(titleText, html) { document.querySelector('#dialog-title').textContent=titleText; document.querySelector('#dialog-body').innerHTML=html; fillIcons(dialog); dialog.showModal(); }
function taskDetail(id) {
  const t=data.tasks.find(task=>task.id===id); if(!t) return;
  const repo=t.repo.split('/').map(encodeURIComponent).join('/');
  const link=/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(t.repo)&&Number.isInteger(t.issue)?`<a class="button outline" href="https://github.com/${repo}/issues/${t.issue}" target="_blank" rel="noopener noreferrer">查看原问题 ${icon('external')}</a>`:'';
  openDialog(`任务 #${t.issue} · ${t.title}`,`${statusLabel(t)}<p class="muted small">${esc(t.repo)} · ${data.demo?'合成演示数据':'本地观察记录'}</p><div class="info-row"><strong>当前进展</strong><span>${esc(t.reason||'暂无附加说明')}</span></div><h3>修复说明</h3><p>${esc(t.summary||'尚未生成修复说明')}</p><p class="muted small">${esc(t.root_cause)}</p><h3>独立验证</h3>${verification(t)}<p class="muted small">本地验证与上游 CI、维护者合并是独立结果。</p>${t.commands.length?`<pre>${esc(t.commands.map(c=>`${c.argv.join(' ')}\n退出码：${c.code}`).join('\n\n'))}</pre>`:''}${t.failure?`<p>${esc(t.failure)}</p>`:''}<h3>涉及文件</h3><pre>${esc(t.files.join('\n')||'尚无改动')}</pre><div class="dialog-actions">${link}${button('关闭','data-action="close"')}</div>`);
}
function confirmControl() {
  const pause=!data.paused;
  openDialog(pause?'暂停助手':'恢复调度许可',`<p>${pause?'停止接收新工作和发布，并请求协调器取消当前聊天。停止确认前仍保留执行位与预留额度。':'允许现有协调器继续按原有范围和额度工作。已请求的取消和停止任务不会因此被重开。'}</p>${data.demo?'<p class="muted small">演示模式：此操作仅更新页面的演示状态。</p>':''}<div class="dialog-actions">${button('暂不操作','data-action="close"')}${button(pause?'确认暂停':'确认恢复','data-action="confirm-control"','primary')}</div>`);
}
document.addEventListener('click',async event=>{
  const target=event.target.closest('button,a'); if(!target) return;
  if(target.dataset.page) { event.preventDefault(); navigate(target.dataset.page); return; }
  if(target.dataset.task) { taskDetail(Number(target.dataset.task)); return; }
  const action=target.dataset.action;
  if(action==='refresh') await refresh(true);
  if(action==='close'||target.id==='close-dialog') dialog.close();
  if(action==='control') confirmControl();
  if(action==='confirm-control') { target.disabled=true; try { const value=await api('/api/control',{action:data.paused?'resume':'pause',revision:data.revision}); dialog.close(); await refresh(); render(); toast(value.message); } catch(error) { toast(error.message); } finally { target.disabled=false; } }
  if(action==='copy') {
    if(!data.configured) { toast('请先创建配置，再复制绑定到该配置的接入说明'); return; }
    try { await navigator.clipboard.writeText(data.setup_prompt); toast('接入说明已复制，请发送给 Codex'); }
    catch { openDialog('接入说明',`<p class="muted">复制以下说明并发送给 Codex。</p><textarea readonly rows="12" aria-label="接入说明">${esc(data.setup_prompt)}</textarea>`); }
  }
});
document.addEventListener('input',event=>{if(event.target.id==='search'){query=event.target.value;document.querySelector('#task-results').innerHTML=filteredTable();}});
document.addEventListener('change',event=>{if(event.target.id==='filter'){filter=event.target.value;document.querySelector('#task-results').innerHTML=filteredTable();}});
document.addEventListener('submit',async event=>{
  if(event.target.id!=='setup-form') return;
  event.preventDefault(); const form=event.target, fields=new FormData(form), submit=form.querySelector('[type=submit]');
  const payload={repository:fields.get('repository'),install:fields.get('install'),tests:fields.get('tests'),reviewed:fields.get('reviewed')==='on',attempts:Number(fields.get('attempts')),publications:Number(fields.get('publications')),minutes:Number(fields.get('minutes'))};
  // Show the exact scope before first-time authorization is persisted.
  openDialog('确认创建配置',`<p>授权仓库：<strong>${esc(payload.repository)}</strong></p><p>每天最多尝试 ${payload.attempts} 个问题、发布 ${payload.publications} 次，模型时间 ${payload.minutes} 分钟。</p><p class="muted small">仅创建新配置；自动运行需另行接入 Codex。</p><div class="dialog-actions">${button('返回检查','data-action="close"')}${button('确认创建','id="save-config"','primary')}</div>`);
  document.querySelector('#save-config').addEventListener('click',async function(){this.disabled=true;submit.disabled=true;try{const value=await api('/api/config/create',payload);dialog.close();await refresh();render();toast(value.message);}catch(error){dialog.close();const el=document.querySelector('#form-error');if(el){el.className='form-error';el.textContent=error.message;}else toast(error.message);}finally{submit.disabled=false;}});
});
window.addEventListener('hashchange',()=>{const next=location.hash.slice(1);if(titles[next]){page=next;render();}});
page=titles[location.hash.slice(1)]?location.hash.slice(1):'overview';
fillIcons();refresh();setInterval(()=>refresh(),15000);
