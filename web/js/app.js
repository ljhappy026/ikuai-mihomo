/* ikuai-mihomo 管理台前端：无构建步骤，原生 JS + 少量 DOM 操作。 */
'use strict';

const state = {
  page: 'status',
  status: {},
  nodes: [],
  subscriptions: [],
  editingSubId: null,
  users: [],
  sources: {},
  geoStatus: {},
  rules: {},
  tasks: {},
  kernel: {},
  connectivity: null,
  logs: { system: [], access: [] },
};

const PAGE_TITLES = {
  status: ['运行状态', '插件运行状态与全局代理控制'],
  subscriptions: ['配置订阅', '订阅管理、一键导入与更新记录'],
  nodes: ['节点列表', '节点测试、编辑与手动切换'],
  sources: ['规则管理', 'GeoIP / Geosite 更新源与定时更新'],
  rules: ['规则列表', '直连 / 代理 / 局域网 IP 三组优先级规则'],
  logs: ['日志', '系统运行日志与客户端代理访问日志'],
  tasks: ['定时任务', '订阅与 Geo 资源自动更新周期'],
};

function esc(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function $(selector) { return document.querySelector(selector); }
function $$(selector) { return Array.from(document.querySelectorAll(selector)); }

/* ------------------------------------------------------------------ 反馈 */

let toastTimer = null;
function toast(message, kind = '') {
  const el = $('#toast');
  if (!el) return;
  const icon = kind === 'ok' ? '✓ ' : kind === 'error' ? '✗ ' : '';
  el.textContent = icon + message;
  el.className = 'toast' + (kind ? ' ' + kind : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add('hidden'), kind === 'error' ? 6500 : 3500);
}

async function api(path, method = 'GET', body) {
  const options = { method, headers: {} };
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    throw new Error('无法连接管理台，请检查网络或容器状态');
  }
  let data;
  try { data = await response.json(); } catch (_) { data = {}; }
  if (!response.ok) throw new Error(data.error || `请求失败（HTTP ${response.status}）`);
  return data;
}

function setBusy(button, busy, text) {
  if (!button) return;
  if (busy) {
    if (button.dataset.busy === '1') return;
    button.dataset.busy = '1';
    button.dataset.origText = button.textContent;
    button.disabled = true;
    button.classList.add('busy');
    button.textContent = text || '处理中…';
  } else {
    if (button.dataset.busy !== '1') return;
    delete button.dataset.busy;
    button.disabled = false;
    button.classList.remove('busy');
    if (button.dataset.origText !== undefined) button.textContent = button.dataset.origText;
  }
}

/**
 * 统一异步操作包装：按钮进入 busy 态，成功 toast，失败 toast，
 * 返回 result（失败返回 undefined），调用方据此决定是否刷新页面。
 */
async function action(fn, successMessage, button) {
  if (button && button.disabled) return undefined;
  setBusy(button, true);
  try {
    const result = await fn();
    if (successMessage) toast(typeof successMessage === 'function' ? successMessage(result) : successMessage, 'ok');
    return result;
  } catch (error) {
    toast(error && error.message ? error.message : String(error), 'error');
    return undefined;
  } finally {
    setBusy(button, false);
  }
}

/* ------------------------------------------------------------------ 登录 */

async function boot() {
  const session = await api('/api/session');
  if (!session.logged_in) {
    $('#login').classList.remove('hidden');
  } else {
    showApp();
  }
  const loginButton = $('#login-form button[type=submit]');
  $('#login-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const result = await action(() => api('/api/login', 'POST', { password: $('#login-password').value }),
      '登录成功', loginButton);
    if (result !== undefined) {
      $('#login-password').value = '';
      showApp();
    }
  });
  $('#logout').addEventListener('click', async (event) => {
    const result = await action(() => api('/api/logout', 'POST', {}), '已退出登录', event.currentTarget);
    if (result !== undefined) location.reload();
  });
  $('#nav').addEventListener('click', (event) => {
    const button = event.target.closest('.nav-item');
    if (button) navigate(button.dataset.page);
  });
  $('#btn-save-all').addEventListener('click', async (event) => {
    const result = await action(() => api('/api/config/apply', 'POST', {}), '配置已应用', event.currentTarget);
    if (result !== undefined) toast('配置已应用并热重载内核', 'ok');
  });
}

function showApp() {
  $('#login').classList.add('hidden');
  $('#app').classList.remove('hidden');
  loadPage(state.page);
}

function navigate(page) {
  state.page = page;
  $$('.nav-item').forEach(item => item.classList.toggle('active', item.dataset.page === page));
  $$('.page').forEach(section => section.classList.toggle('hidden', section.id !== `page-${page}`));
  const [title, sub] = PAGE_TITLES[page] || ['', ''];
  $('#page-title').textContent = title;
  $('#page-sub').textContent = sub;
  loadPage(page);
}

async function loadPage(page) {
  try {
    if (page === 'status') await loadStatusPage();
    if (page === 'subscriptions') await loadSubscriptions();
    if (page === 'nodes') await loadNodes();
    if (page === 'sources') await loadSources();
    if (page === 'rules') await loadRules();
    if (page === 'logs') await loadLogs();
    if (page === 'tasks') await loadTasks();
  } catch (error) { toast('加载页面失败：' + (error.message || error), 'error'); }
}

/* ------------------------------------------------------------------ 运行状态 */

function checkResultHTML(label, data) {
  if (!data) return `<span class="tag">${esc(label)} 未检测</span>`;
  if (data.ok) return `<span class="tag ok" title="HTTP ${esc(data.status)}">${esc(label)} ${esc(data.status)}</span>`;
  return `<span class="tag bad" title="${esc(data.error || '')}">${esc(label)} ${esc(data.error || '失败')}</span>`;
}

async function loadStatusPage() {
  state.status = await api('/api/status');
  state.kernel = await api('/api/kernel');
  state.nodes = (await api('/api/nodes')).nodes || [];
  state.users = (await api('/api/users')).users || [];
  const s = state.status;
  $('#side-version').textContent = `内核 ${s.version}`;
  $('#status-dot').className = 'dot ' + (s.running ? 'ok' : 'bad');
  $('#status-text').textContent = s.running ? '内核运行中' : '内核未运行';

  const checks = state.connectivity && state.connectivity.length
    ? state.connectivity
    : (s.connectivity_targets || []).map(t => ({ name: t.name, url: t.url, direct: null, proxy: null }));
  const nodeOptions = state.nodes.map(n => `<option value="${esc(n.name)}">${esc(n.name)} · ${esc(n.type)}</option>`).join('');
  const hasProxyCheck = state.connectivity && state.connectivity.some(c => c.proxy);

  $('#page-status').innerHTML = `
    <div class="grid cols-2 stack">
      <div class="card">
        <h2>运行状态 <span class="small muted">${esc(s.version)}</span></h2>
        <div class="row">
          <span class="tag ${s.running ? 'ok' : 'bad'}">${s.running ? '运行中' : '已停止'}</span>
          <span class="muted small">节点 ${s.node_count} 个 · 代理账号 ${s.user_count} 个</span>
        </div>
        <div class="divider"></div>
        <div class="spread"><span>总代理开关</span>
          <label class="switch"><input type="checkbox" id="cfg-proxy" ${s.proxy_enabled ? 'checked' : ''}></label></div>
        <div class="spread" style="margin-top:10px"><span>代理模式</span>
          <div class="segmented" id="mode-group">
            <button data-mode="global" class="${s.mode === 'global' ? 'active' : ''}">全局代理</button>
            <button data-mode="rule" class="${s.mode === 'rule' ? 'active' : ''}">规则代理</button>
            <button data-mode="direct" class="${s.mode === 'direct' ? 'active' : ''}">直连</button>
          </div>
        </div>
        <div class="divider"></div>
        <div class="spread"><div>
          <div>本机透明代理</div>
          <div class="hint">开启后，局域网设备网关指向本插件 IP 即可透明代理</div>
        </div><label class="switch"><input type="checkbox" id="cfg-transparent" ${s.transparent_enabled ? 'checked' : ''}></label></div>
        ${!s.transparent_available ? '<div class="warn-box" style="margin-top:8px">当前容器未启用 host 网络 / TUN 设备，透明代理开关不会生效。请使用 docker-compose.transparent.yml 部署。</div>' : ''}
      </div>

      <div class="card">
        <h2>连通性检查 <button id="btn-check" class="ghost small">重新检测</button></h2>
        <div class="grid cols-2" id="check-grid">
          ${checks.map(c => `<div class="check-card"><div>
            <div class="check-name">${esc(c.name)}</div>
            <div class="check-state muted small">${esc(c.url || '')}</div>
            <div class="row" style="margin-top:4px">${checkResultHTML('直连', c.direct)}${hasProxyCheck ? checkResultHTML('代理', c.proxy) : ''}</div>
          </div></div>`).join('') || '<div class="muted small">未配置检测目标</div>'}
        </div>
        <div class="hint" style="margin-top:10px" id="check-hint">
          ${state.connectivity ? (state.connectivity.length ? '检测完成：直连=不经代理，代理=经本地 mihomo 端口' : '未配置检测目标') : '尚未检测，点击「重新检测」开始'}
        </div>
      </div>

      <div class="card">
        <h2>节点信息 <span class="small muted">当前：${esc(s.selected_node || '未选择')}</span></h2>
        <div class="table-wrap"><table><thead><tr><th>节点</th><th>类型</th><th>延迟</th><th>操作</th></tr></thead><tbody>
          ${state.nodes.slice(0, 12).map(n => `<tr>
            <td>${esc(n.name)}${n.name === s.selected_node ? ' <span class="tag ok">生效</span>' : ''}</td>
            <td>${esc(n.type)}</td>
            <td class="latency" data-latency="${esc(n.name)}">—</td>
            <td><button class="ghost small btn-test" data-name="${esc(n.name)}">测速</button>
                <button class="primary small btn-switch" data-name="${esc(n.name)}">切换</button></td>
          </tr>`).join('') || '<tr><td colspan="4" class="muted">暂无节点，请到「配置订阅」添加</td></tr>'}
        </tbody></table></div>
      </div>

      <div class="card">
        <h2>mihomo 内核 <span class="small muted">${esc(state.kernel.latest || '')}</span></h2>
        <div class="spread"><span>当前版本</span><strong>${esc(s.version)}</strong></div>
        <div class="spread" style="margin-top:8px"><span>上次检查</span><span class="muted small">${esc(state.kernel.last_check || '从未检查')}</span></div>
        <div class="row" style="margin-top:14px">
          <button id="btn-kernel-check" class="ghost">检查新版本</button>
          <button id="btn-kernel-update" class="primary">一键在线更新内核</button>
        </div>
        <div class="row" style="margin-top:10px">
          <button id="btn-install-ui" class="ghost">安装节点面板（metacubexd）</button>
          <a class="ghost small" href="/ui/" target="_blank" style="text-decoration:none;display:inline-block;padding:7px 13px;border:1px solid var(--border);border-radius:7px">打开 /ui/</a>
        </div>
        <div class="divider"></div>
        <h2>管理密码</h2>
        <div class="row"><input type="password" id="new-admin-pass" placeholder="输入新管理密码">
          <button id="btn-change-pass" class="ghost">修改</button></div>
      </div>

      <div class="card" style="grid-column:1/-1">
        <h2>客户端代理配置 <span class="small muted">HTTP / SOCKS5 同一端口 ${esc(s.client_proxy_port || s.proxy_port)} · 管理台 ${esc(s.panel_port)}</span></h2>
        <div class="row"><input id="new-user-name" placeholder="用户名" style="width:180px">
          <input id="new-user-pass" placeholder="密码" style="width:200px">
          <button id="btn-add-user" class="primary">新增账号</button></div>
        <div class="divider"></div>
        <div class="table-wrap"><table><thead><tr><th>账号</th><th>状态</th><th>操作</th></tr></thead><tbody>
          ${state.users.map(u => `<tr><td>${esc(u.username)}</td>
            <td><span class="tag ${u.enabled ? 'ok' : 'warn'}">${u.enabled ? '启用' : '停用'}</span></td>
            <td><button class="ghost small btn-user-toggle" data-id="${esc(u.id)}" data-enabled="${u.enabled}">${u.enabled ? '停用' : '启用'}</button>
                <button class="ghost small btn-user-pass" data-id="${esc(u.id)}">改密</button>
                <button class="danger small btn-user-del" data-id="${esc(u.id)}">删除</button></td></tr>`).join('') ||
            '<tr><td colspan="3" class="muted">未配置账号时代理免认证，建议至少添加一个账号</td></tr>'}
        </tbody></table></div>
        <div class="hint" style="margin-top:8px">客户端填写：代理类型 HTTP 或 SOCKS5，地址为爱快 LAN IP 或 172.18.20.1，端口 ${esc(s.client_proxy_port || s.proxy_port)}（不是容器内端口 ${esc(s.proxy_port)}）。一人一账号。</div>
      </div>
    </div>`;

  // 连通性检查：显示检测中状态，完成后写入结果并提示
  $('#btn-check').onclick = async (event) => {
    const button = event.currentTarget;
    setBusy(button, true, '检测中…');
    $('#check-hint').textContent = '正在检测，请稍候（每个目标最多 8 秒）…';
    try {
      const result = await api('/api/status/connectivity', 'POST', {});
      state.connectivity = result.results || [];
      // 只重绘连通性卡片，避免整页刷新丢失其它状态
      const grid = $('#check-grid');
      if (grid) {
        grid.innerHTML = state.connectivity.length
          ? state.connectivity.map(c => `<div class="check-card"><div>
              <div class="check-name">${esc(c.name)}</div>
              <div class="check-state muted small">${esc(c.url || '')}</div>
              <div class="row" style="margin-top:4px">${checkResultHTML('直连', c.direct)}${checkResultHTML('代理', c.proxy)}</div>
            </div></div>`).join('')
          : '<div class="muted small">未配置检测目标</div>';
      }
      const okCount = state.connectivity.filter(c => c.direct && c.direct.ok).length;
      toast(`检测完成：${okCount}/${state.connectivity.length} 个目标直连可达`, 'ok');
    } catch (error) {
      toast('连通性检测失败：' + error.message, 'error');
      $('#check-hint').textContent = '检测失败，请查看系统日志';
    } finally {
      setBusy(button, false);
    }
  };
  $('#mode-group').onclick = async (event) => {
    const button = event.target.closest('button[data-mode]');
    if (!button) return;
    const result = await action(() => api('/api/settings', 'PUT', { mode: button.dataset.mode }),
      `代理模式已切换为 ${button.dataset.mode}`, button);
    if (result !== undefined) loadStatusPage();
  };
  $('#cfg-proxy').onchange = async (event) => {
    const result = await action(() => api('/api/settings', 'PUT', { proxy_enabled: event.target.checked }),
      '代理开关已更新');
    if (result !== undefined) loadStatusPage();
  };
  $('#cfg-transparent').onchange = async (event) => {
    const result = await action(() => api('/api/settings', 'PUT', { transparent_enabled: event.target.checked }),
      '透明代理设置已更新');
    if (result !== undefined) loadStatusPage();
  };
  $('#btn-kernel-check').onclick = async (event) => {
    const info = await action(() => api('/api/kernel/check', 'POST', {}), null, event.currentTarget);
    if (info !== undefined) {
      toast(info.update_available ? `发现新版本 ${info.latest}` : `已是最新版本 ${info.latest}`,
        info.update_available ? '' : 'ok');
      loadStatusPage();
    }
  };
  $('#btn-kernel-update').onclick = async (event) => {
    if (!confirm('更新内核会短暂中断代理，确认继续？')) return;
    const result = await action(() => api('/api/kernel/update', 'POST', {}), '内核更新完成', event.currentTarget);
    if (result !== undefined) loadStatusPage();
  };
  $('#btn-install-ui').onclick = async (event) => {
    await action(() => api('/api/ui/install', 'POST', {}), '节点面板已安装，可打开 /ui/', event.currentTarget);
  };
  $('#btn-change-pass').onclick = async (event) => {
    const password = $('#new-admin-pass').value;
    if (!password) return toast('请输入新密码', 'error');
    const result = await action(() => api('/api/admin/password', 'PUT', { password }), '管理密码已修改', event.currentTarget);
    if (result !== undefined) $('#new-admin-pass').value = '';
  };
  $('#btn-add-user').onclick = async (event) => {
    const username = $('#new-user-name').value.trim();
    const password = $('#new-user-pass').value;
    const result = await action(() => api('/api/users', 'POST', { username, password }), '账号已添加', event.currentTarget);
    if (result !== undefined) loadStatusPage();
  };
  $$('.btn-user-toggle').forEach(button => button.onclick = async () => {
    const result = await action(() => api('/api/users/' + encodeURIComponent(button.dataset.id), 'PUT',
      { enabled: button.dataset.enabled !== 'true' }), '账号状态已更新', button);
    if (result !== undefined) loadStatusPage();
  });
  $$('.btn-user-pass').forEach(button => button.onclick = async () => {
    const password = prompt('输入新密码');
    if (!password) return;
    await action(() => api('/api/users/' + encodeURIComponent(button.dataset.id), 'PUT', { password }), '密码已更新', button);
  });
  $$('.btn-user-del').forEach(button => button.onclick = async () => {
    if (!confirm('确认删除该账号？')) return;
    const result = await action(() => api('/api/users/' + encodeURIComponent(button.dataset.id), 'DELETE'), '账号已删除', button);
    if (result !== undefined) loadStatusPage();
  });
  $$('.btn-test').forEach(button => button.onclick = async () => {
    const cell = $(`[data-latency="${CSS.escape(button.dataset.name)}"]`);
    if (cell) cell.textContent = '测试中…';
    const result = await action(() => api('/api/nodes/test', 'POST', { name: button.dataset.name, kind: 'url' }), null, button);
    if (cell) cell.textContent = result === undefined ? '失败' : (result.ok ? result.latency_ms + ' ms' : '失败');
  });
  $$('.btn-switch').forEach(button => button.onclick = async () => {
    const result = await action(() => api('/api/nodes/switch', 'POST', { name: button.dataset.name }),
      '已切换节点：' + button.dataset.name, button);
    if (result !== undefined) loadStatusPage();
  });
}

/* ------------------------------------------------------------------ 订阅 */

function subscriptionCard(sub) {
  if (state.editingSubId === sub.id) {
    return `<div class="card" style="padding:14px;background:#0d1117;border-color:var(--accent)">
      <div class="stack">
        <label class="field">名称<input id="edit-sub-name" value="${esc(sub.name)}"></label>
        <label class="field">订阅链接<input id="edit-sub-url" value="${esc(sub.url)}"></label>
        <label class="field">User-Agent（可选）<input id="edit-sub-ua" value="${esc(sub.user_agent || '')}" placeholder="clash.meta"></label>
        <div class="spread"><span>启用该订阅</span>
          <label class="switch"><input type="checkbox" id="edit-sub-enabled" ${sub.enabled ? 'checked' : ''}></label></div>
        <div class="row">
          <button id="btn-sub-save" class="primary">保存修改</button>
          <button id="btn-sub-cancel" class="ghost">取消</button>
        </div>
      </div>
    </div>`;
  }
  return `<div class="card" style="padding:12px;background:#0d1117">
    <div class="spread"><strong>${esc(sub.name)}</strong><span class="tag ${sub.enabled ? 'ok' : 'warn'}">${sub.enabled ? '启用' : '停用'}</span></div>
    <div class="small muted" style="margin:6px 0;word-break:break-all">${esc(sub.url)}</div>
    ${sub.user_agent ? `<div class="small muted">UA：${esc(sub.user_agent)}</div>` : ''}
    <div class="small muted">节点 ${sub.node_count || 0} 个 · 最后成功 ${esc(sub.last_success || '从未')}</div>
    ${sub.last_error ? `<div class="small" style="color:var(--red)">${esc(sub.last_error)}</div>` : ''}
    <div class="row" style="margin-top:10px">
      <button class="primary small btn-sub-update" data-id="${esc(sub.id)}">立即更新</button>
      <button class="ghost small btn-sub-edit" data-id="${esc(sub.id)}">编辑</button>
      <button class="ghost small btn-sub-toggle" data-id="${esc(sub.id)}" data-enabled="${sub.enabled}">${sub.enabled ? '停用' : '启用'}</button>
      <button class="danger small btn-sub-del" data-id="${esc(sub.id)}">删除</button>
    </div>
  </div>`;
}

async function loadSubscriptions() {
  state.subscriptions = (await api('/api/subscriptions')).subscriptions || [];
  if (state.editingSubId && !state.subscriptions.some(s => s.id === state.editingSubId)) state.editingSubId = null;
  $('#page-subscriptions').innerHTML = `
    <div class="grid cols-2 stack">
      <div class="card">
        <h2>新增订阅</h2>
        <div class="stack">
          <label class="field">名称<input id="sub-name" placeholder="我的机场"></label>
          <label class="field">订阅链接<input id="sub-url" placeholder="https://example.com/sub?token=..."></label>
          <label class="field">User-Agent（可选）<input id="sub-ua" placeholder="clash.meta"></label>
          <button id="btn-add-sub" class="primary">添加并立即更新</button>
        </div>
        <div class="divider"></div>
        <h2>一键导入</h2>
        <div class="hint">粘贴订阅地址，或每行一条 ss:// / ssr:// / vmess:// / vless:// / trojan:// / hysteria:// 分享链接</div>
        <textarea id="import-content" placeholder="在此粘贴订阅链接或节点分享链接"></textarea>
        <button id="btn-import" class="ghost">一键导入</button>
      </div>
      <div class="card">
        <h2>订阅列表 <button id="btn-update-all" class="ghost small">更新全部</button></h2>
        <div class="stack">${state.subscriptions.map(subscriptionCard).join('') || '<div class="muted">暂无订阅</div>'}</div>
      </div>
    </div>`;

  $('#btn-add-sub').onclick = async (event) => {
    const button = event.currentTarget;
    setBusy(button, true, '添加并更新中…');
    try {
      const added = await api('/api/subscriptions', 'POST', {
        name: $('#sub-name').value, url: $('#sub-url').value, user_agent: $('#sub-ua').value
      });
      const result = await api('/api/subscriptions/update-all', 'POST', {});
      toast(`订阅「${added.name}」已添加；更新成功 ${result.success}，失败 ${result.failed}`,
        result.failed ? 'error' : 'ok');
      $('#sub-name').value = ''; $('#sub-url').value = ''; $('#sub-ua').value = '';
      loadSubscriptions();
    } catch (error) {
      toast('添加订阅失败：' + error.message, 'error');
    } finally {
      setBusy(button, false);
    }
  };
  $('#btn-import').onclick = async (event) => {
    const result = await action(() => api('/api/import', 'POST', { content: $('#import-content').value }),
      r => `导入完成：${r.imported_nodes || r.nodes || 0} 个节点`, event.currentTarget);
    if (result !== undefined) { $('#import-content').value = ''; loadSubscriptions(); }
  };
  $('#btn-update-all').onclick = async (event) => {
    const result = await action(() => api('/api/subscriptions/update-all', 'POST', {}), null, event.currentTarget);
    if (result !== undefined) {
      toast(`订阅更新完成：成功 ${result.success}，失败 ${result.failed}`, result.failed ? 'error' : 'ok');
      loadSubscriptions();
    }
  };
  $$('.btn-sub-update').forEach(button => button.onclick = async () => {
    const result = await action(() => api(`/api/subscriptions/${encodeURIComponent(button.dataset.id)}/update`, 'POST', {}),
      r => `更新成功，解析到 ${r.nodes} 个节点`, button);
    if (result !== undefined) loadSubscriptions();
  });
  $$('.btn-sub-toggle').forEach(button => button.onclick = async () => {
    const result = await action(() => api(`/api/subscriptions/${encodeURIComponent(button.dataset.id)}`, 'PUT',
      { enabled: button.dataset.enabled !== 'true' }), '订阅状态已更新', button);
    if (result !== undefined) loadSubscriptions();
  });
  $$('.btn-sub-edit').forEach(button => button.onclick = () => {
    state.editingSubId = button.dataset.id;
    loadSubscriptions();
  });
  const cancel = $('#btn-sub-cancel');
  if (cancel) cancel.onclick = () => { state.editingSubId = null; loadSubscriptions(); };
  const save = $('#btn-sub-save');
  if (save) save.onclick = async (event) => {
    const url = $('#edit-sub-url').value.trim();
    const result = await action(() => api(`/api/subscriptions/${encodeURIComponent(state.editingSubId)}`, 'PUT', {
      name: $('#edit-sub-name').value.trim(),
      url: url,
      user_agent: $('#edit-sub-ua').value.trim(),
      enabled: $('#edit-sub-enabled').checked,
    }), '订阅参数已保存', event.currentTarget);
    if (result !== undefined) { state.editingSubId = null; loadSubscriptions(); }
  };
  $$('.btn-sub-del').forEach(button => button.onclick = async () => {
    if (!confirm('确认删除该订阅？')) return;
    const result = await action(() => api(`/api/subscriptions/${encodeURIComponent(button.dataset.id)}`, 'DELETE'), '订阅已删除', button);
    if (result !== undefined) loadSubscriptions();
  });
}

/* ------------------------------------------------------------------ 节点 */

async function loadNodes() {
  state.nodes = (await api('/api/nodes')).nodes || [];
  $('#page-nodes').innerHTML = `
    <div class="grid cols-2 stack">
      <div class="card">
        <h2>手动新增节点</h2>
        <div class="hint">支持 ss / ssr / vmess / vless / trojan / hysteria / hysteria2 / http / socks5</div>
        <textarea id="node-link" placeholder="vmess://... 或 ss://..." style="min-height:90px"></textarea>
        <button id="btn-add-node" class="primary">添加节点</button>
        <div class="divider"></div>
        <h2>按配置新增</h2>
        <textarea id="node-config" placeholder='{"name":"my-node","type":"ss","server":"1.2.3.4","port":8388,"cipher":"aes-256-gcm","password":"xxx"}'></textarea>
        <button id="btn-add-node-config" class="ghost">添加配置</button>
      </div>
      <div class="card">
        <h2>节点列表 <span class="small muted">${state.nodes.length} 个</span></h2>
        <div class="table-wrap"><table><thead><tr><th>名称</th><th>类型 / 来源</th><th>测试</th><th>操作</th></tr></thead><tbody>
          ${state.nodes.map(node => `<tr>
            <td>${esc(node.name)}</td>
            <td>${esc(node.type)}<div class="small">${esc(node.source)}</div></td>
            <td><button class="ghost small btn-node-test" data-name="${esc(node.name)}" data-kind="ping">Ping</button>
                <button class="ghost small btn-node-test" data-name="${esc(node.name)}" data-kind="tcping">TCPing</button>
                <button class="ghost small btn-node-test" data-name="${esc(node.name)}" data-kind="url">URL</button>
                <div class="small node-result" data-result="${esc(node.name)}"></div></td>
            <td>${node.source === 'manual' ? `<button class="ghost small btn-node-edit" data-id="${esc(node.id)}">编辑</button>
                <button class="danger small btn-node-del" data-id="${esc(node.id)}">删除</button>` : '<span class="small muted">来自订阅</span>'}</td>
          </tr>`).join('') || '<tr><td colspan="4" class="muted">暂无节点</td></tr>'}
        </tbody></table></div>
      </div>
    </div>`;

  $('#btn-add-node').onclick = async (event) => {
    const result = await action(() => api('/api/nodes', 'POST', { link: $('#node-link').value.trim() }), '节点已添加', event.currentTarget);
    if (result !== undefined) { $('#node-link').value = ''; loadNodes(); }
  };
  $('#btn-add-node-config').onclick = async (event) => {
    let config;
    try { config = JSON.parse($('#node-config').value); }
    catch (error) { return toast('JSON 格式错误：' + error.message, 'error'); }
    const result = await action(() => api('/api/nodes/config', 'POST', config), '节点已添加', event.currentTarget);
    if (result !== undefined) { $('#node-config').value = ''; loadNodes(); }
  };
  $$('.btn-node-test').forEach(button => button.onclick = async () => {
    const cell = $(`[data-result="${CSS.escape(button.dataset.name)}"]`);
    if (cell) cell.textContent = '测试中…';
    const result = await action(() => api('/api/nodes/test', 'POST', { name: button.dataset.name, kind: button.dataset.kind }), null, button);
    if (cell) cell.textContent = result === undefined ? '失败' : (result.ok ? `${button.dataset.kind}: ${result.latency_ms ?? '-'} ms` : `${button.dataset.kind}: 失败`);
  });
  $$('.btn-node-del').forEach(button => button.onclick = async () => {
    if (!confirm('确认删除该节点？')) return;
    const result = await action(() => api(`/api/nodes/${encodeURIComponent(button.dataset.id)}`, 'DELETE'), '节点已删除', button);
    if (result !== undefined) loadNodes();
  });
  $$('.btn-node-edit').forEach(button => button.onclick = async () => {
    const node = state.nodes.find(item => item.id === button.dataset.id);
    if (!node) return;
    const json = prompt('编辑节点 JSON（不要修改 id）', JSON.stringify(node, null, 2));
    if (!json) return;
    let patch;
    try { patch = JSON.parse(json); }
    catch (error) { return toast('JSON 格式错误：' + error.message, 'error'); }
    const result = await action(() => api(`/api/nodes/${encodeURIComponent(node.id)}`, 'PUT', patch), '节点已保存', button);
    if (result !== undefined) loadNodes();
  });
}

/* ------------------------------------------------------------------ 规则管理 */

async function loadSources() {
  const data = await api('/api/sources');
  state.sources = data.sources;
  state.geoStatus = data.status;
  const geoHTML = ['geoip', 'geosite'].map(category => {
    const config = state.sources[category] || {};
    const status = state.geoStatus[category] || {};
    return `<div class="card">
      <h2>${category.toUpperCase()} <span class="small muted">最后成功 ${esc(status.last_success || '从未')}</span></h2>
      <label class="field">更新源
        <select data-source="${category}" id="select-${category}">
          ${(config.options || []).map(option => `<option value="${esc(option.name)}" ${option.name === config.active ? 'selected' : ''}>${esc(option.name)}</option>`).join('')}
        </select>
      </label>
      <div class="hint" style="margin:6px 0;word-break:break-all">${esc((config.options || []).find(o => o.name === config.active)?.url || '')}</div>
      <div class="row" style="margin-top:12px">
        <button class="primary small btn-geo-update" data-category="${category}">手动更新</button>
        <button class="ghost small btn-source-remove" data-category="${category}">删除当前源</button>
      </div>
      <div class="row" style="margin-top:12px">
        <input class="new-source-name" data-category="${category}" placeholder="自定义源名称" style="width:160px">
        <input class="new-source-url" data-category="${category}" placeholder="https://.../file.dat">
        <button class="ghost small btn-source-add" data-category="${category}">新增源</button>
      </div>
      <div class="hint" style="margin-top:8px">已缓存：${(status.files || []).map(f => `${esc(f.name)} (${Math.round(f.bytes / 1024)}KB)`).join('、') || '无'}</div>
    </div>`;
  }).join('');

  $('#page-sources').innerHTML = `
    <div class="grid cols-2 stack">${geoHTML}
      <div class="card" style="grid-column:1/-1">
        <h2>内置说明</h2>
        <div class="hint">每个资源内置多个备选源，主源失败时会自动依次尝试其余源。所有源地址均可在上方修改；更新成功时间会持久化保存。定时任务请在「定时任务」页配置。</div>
        <div class="divider"></div>
        <div class="row"><button id="btn-update-all-geo" class="primary">同时更新 GeoIP 与 Geosite</button></div>
      </div>
    </div>`;

  $$(`select[data-source]`).forEach(select => select.onchange = async (event) => {
    const result = await action(() => api(`/api/sources/${select.dataset.source}/active`, 'PUT', { name: select.value }),
      '已切换更新源', event.currentTarget);
    if (result !== undefined) loadSources();
  });
  $$('.btn-geo-update').forEach(button => button.onclick = async () => {
    const result = await action(() => api(`/api/geo/${button.dataset.category}/update`, 'POST', {}),
      `${button.dataset.category.toUpperCase()} 更新成功`, button);
    if (result !== undefined) loadSources();
  });
  $('#btn-update-all-geo').onclick = async (event) => {
    const result = await action(() => api('/api/geo/update-all', 'POST', {}), null, event.currentTarget);
    if (result !== undefined) {
      toast(`GeoIP ${result.geoip.ok ? '成功' : '失败'}，Geosite ${result.geosite.ok ? '成功' : '失败'}`);
      loadSources();
    }
  };
  $$('.btn-source-add').forEach(button => button.onclick = async () => {
    const category = button.dataset.category;
    const name = $(`.new-source-name[data-category="${category}"]`).value;
    const url = $(`.new-source-url[data-category="${category}"]`).value;
    const result = await action(() => api(`/api/sources/${category}`, 'POST', { name, url }), '更新源已添加', button);
    if (result !== undefined) loadSources();
  });
  $$('.btn-source-remove').forEach(button => button.onclick = async () => {
    const category = button.dataset.category;
    const select = $(`#select-${category}`);
    if (!confirm(`确认删除源「${select.value}」？`)) return;
    const result = await action(() => api(`/api/sources/${category}/${encodeURIComponent(select.value)}`, 'DELETE'), '更新源已删除', button);
    if (result !== undefined) loadSources();
  });
}

/* ------------------------------------------------------------------ 规则列表 */

async function loadRules() {
  state.rules = await api('/api/rules');
  const r = state.rules;
  const area = (id, title, hint, value) => `
    <label class="field">${title}<textarea id="${id}" placeholder="${hint}">${esc((value || []).join('\n'))}</textarea></label>`;

  $('#page-rules').innerHTML = `
    <div class="grid cols-2 stack">
      <div class="card">
        <h2>直连列表 <span class="tag ok">优先级最高 · 全部模式生效</span></h2>
        ${area('direct-domains', '域名直连（一行一条）', 'example.com\n*.local', r.direct_domains)}
        <button class="primary small btn-rule-save" data-field="direct_domains" style="margin:8px 0">保存域名直连</button>
        ${area('direct-ips', 'IP / IP 段直连（一行一条）', '223.5.5.5\n192.168.0.0/24', r.direct_ips)}
        <button class="primary small btn-rule-save" data-field="direct_ips" style="margin-top:8px">保存 IP 直连</button>
      </div>
      <div class="card">
        <h2>代理列表</h2>
        ${area('proxy-domains', '域名代理（一行一条）', 'google.com', r.proxy_domains)}
        <button class="primary small btn-rule-save" data-field="proxy_domains" style="margin:8px 0">保存域名代理</button>
        ${area('proxy-ips', 'IP / IP 段代理（一行一条）', '8.8.8.8', r.proxy_ips)}
        <button class="primary small btn-rule-save" data-field="proxy_ips" style="margin-top:8px">保存 IP 代理</button>
      </div>
      <div class="card" style="grid-column:1/-1">
        <h2>局域网 IP 列表 <span class="small muted">默认预置标准内网段，不建议修改</span></h2>
        <div class="grid cols-2">
          ${area('lan-ipv4', 'IPv4 局域网直连段', '10.0.0.0/8', r.lan_ipv4)}
          ${area('lan-ipv6', 'IPv6 局域网直连段', 'fc00::/7', r.lan_ipv6)}
        </div>
        <div class="warn-box" style="margin:10px 0">如需代理某个内网 IP，请把它从本列表移除，并添加到上方「代理列表」。</div>
        <div class="row">
          <button class="primary btn-rule-save" data-field="lan_ipv4">保存 IPv4</button>
          <button class="primary btn-rule-save" data-field="lan_ipv6">保存 IPv6</button>
          <button id="btn-reset-lan" class="ghost">恢复默认内网段</button>
        </div>
      </div>
    </div>`;

  const map = {
    direct_domains: 'direct-domains', direct_ips: 'direct-ips',
    proxy_domains: 'proxy-domains', proxy_ips: 'proxy-ips',
    lan_ipv4: 'lan-ipv4', lan_ipv6: 'lan-ipv6',
  };
  $$('.btn-rule-save').forEach(button => button.onclick = async () => {
    const field = button.dataset.field;
    const values = $(`#${map[field]}`).value.split('\n').map(v => v.trim()).filter(Boolean);
    const result = await action(() => api(`/api/rules/${field}`, 'PUT', { values }), '规则已保存', button);
    if (result !== undefined) loadRules();
  });
  $('#btn-reset-lan').onclick = async (event) => {
    if (!confirm('确认恢复标准内网段？')) return;
    const result = await action(() => api('/api/rules/reset-lan', 'POST', {}), '已恢复默认内网段', event.currentTarget);
    if (result !== undefined) loadRules();
  };
}

/* ------------------------------------------------------------------ 日志 */

async function loadLogs() {
  const [system, access] = await Promise.all([
    api('/api/logs/system?lines=500'), api('/api/logs/access?lines=500')
  ]);
  state.logs = { system: system.lines || [], access: access.lines || [] };
  $('#page-logs').innerHTML = `
    <div class="grid cols-2 stack">
      <div class="card">
        <h2>系统运行日志 <span class="row"><button id="btn-refresh-system" class="ghost small">刷新</button>
          <button id="btn-clear-system" class="danger small">清空</button></span></h2>
        <div class="log-view" id="log-system">${esc(state.logs.system.join('\n')) || '（暂无日志）'}</div>
      </div>
      <div class="card">
        <h2>客户端代理日志 <span class="row"><button id="btn-refresh-access" class="ghost small">刷新</button>
          <button id="btn-clear-access" class="danger small">清空</button></span></h2>
        <div class="log-view" id="log-access">${esc(state.logs.access.join('\n')) || '（暂无日志）'}</div>
        <div class="hint" style="margin-top:8px">格式：时间 | 来源 IP | 账号 | 协议 | 访问目标</div>
      </div>
    </div>`;
  const scroll = () => {
    ['log-system', 'log-access'].forEach(id => { const el = document.getElementById(id); if (el) el.scrollTop = el.scrollHeight; });
  };
  scroll();
  $('#btn-refresh-system').onclick = async (event) => {
    setBusy(event.currentTarget, true, '刷新中…');
    try { await loadLogs(); toast('日志已刷新', 'ok'); }
    catch (error) { toast('刷新失败：' + error.message, 'error'); }
    finally { setBusy(event.currentTarget, false); }
  };
  $('#btn-refresh-access').onclick = async (event) => {
    setBusy(event.currentTarget, true, '刷新中…');
    try { await loadLogs(); toast('日志已刷新', 'ok'); }
    catch (error) { toast('刷新失败：' + error.message, 'error'); }
    finally { setBusy(event.currentTarget, false); }
  };
  $('#btn-clear-system').onclick = async (event) => {
    if (!confirm('确认清空系统日志？')) return;
    const result = await action(() => api('/api/logs/system', 'DELETE'), '系统日志已清空', event.currentTarget);
    if (result !== undefined) loadLogs();
  };
  $('#btn-clear-access').onclick = async (event) => {
    if (!confirm('确认清空代理访问日志？')) return;
    const result = await action(() => api('/api/logs/access', 'DELETE'), '访问日志已清空', event.currentTarget);
    if (result !== undefined) loadLogs();
  };
}

/* ------------------------------------------------------------------ 定时任务 */

async function loadTasks() {
  state.tasks = await api('/api/tasks');
  state.status = await api('/api/status');
  const meta = state.status.metadata || {};
  const labels = {
    subscription: '订阅自动更新', geoip: 'GeoIP 自动更新',
    geosite: 'Geosite 自动更新', kernel_check: '内核版本检查',
  };
  $('#page-tasks').innerHTML = `
    <div class="card stack">
      <h2>定时任务</h2>
      ${Object.entries(labels).map(([key, label]) => {
        const item = state.tasks[key] || { enabled: false, interval_hours: 24 };
        return `<div class="card" style="background:#0d1117;padding:14px">
          <div class="spread"><div><strong>${label}</strong>
            <div class="small muted">最后成功：${esc(meta[key]?.last_success || '从未')}</div></div>
            <label class="switch"><input type="checkbox" class="task-enabled" data-key="${key}" ${item.enabled ? 'checked' : ''}></label></div>
          <div class="row" style="margin-top:10px">
            <span class="small muted">更新周期</span>
            <input type="number" class="task-interval" data-key="${key}" value="${item.interval_hours}" min="0.1" max="720" step="0.5" style="width:110px">
            <span class="small muted">小时</span>
            <button class="ghost small btn-task-save" data-key="${key}">保存</button>
            <button class="ghost small btn-task-run" data-key="${key}">立即执行</button>
          </div>
        </div>`;
      }).join('')}
    </div>`;
  $$('.btn-task-save').forEach(button => button.onclick = async () => {
    const key = button.dataset.key;
    const enabled = $(`.task-enabled[data-key="${key}"]`).checked;
    const interval = Number($(`.task-interval[data-key="${key}"]`).value);
    const result = await action(() => api(`/api/tasks/${key}`, 'PUT', { enabled, interval_hours: interval }),
      '定时任务已保存', button);
    if (result !== undefined) loadTasks();
  });
  $$('.btn-task-run').forEach(button => button.onclick = async () => {
    const key = button.dataset.key;
    const routes = {
      subscription: ['/api/subscriptions/update-all', '订阅更新完成'],
      geoip: ['/api/geo/geoip/update', 'GeoIP 更新完成'],
      geosite: ['/api/geo/geosite/update', 'Geosite 更新完成'],
      kernel_check: ['/api/kernel/check', '内核检查完成'],
    };
    const [path, message] = routes[key];
    const result = await action(() => api(path, 'POST', {}), message, button);
    if (result !== undefined) loadTasks();
  });
}

boot().catch(error => toast('初始化失败：' + error.message, 'error'));
setInterval(async () => {
  if (state.page === 'logs') return;
  try {
    const status = await api('/api/status');
    $('#status-dot').className = 'dot ' + (status.running ? 'ok' : 'bad');
    $('#status-text').textContent = status.running ? '内核运行中' : '内核未运行';
  } catch (_) { /* 静默忽略轮询失败 */ }
}, 15000);
