(function () {
  'use strict';

  const PANEL_TITLES = {
    diagnostics: 'System diagnostics',
    memory: 'Continuity memory',
    plugins: 'Plugin registry',
    settings: 'Interface settings',
  };

  const HEALTH_LABELS = {
    healthy: 'Healthy',
    degraded: 'Degraded',
    unavailable: 'Unavailable',
    unhealthy: 'Fault',
    unknown: 'Unknown',
    active: 'Active',
    error: 'Error',
    incompatible: 'Incompatible',
    disabled: 'Disabled',
    discovered: 'Discovered',
    installed: 'Installed',
    loaded: 'Loaded',
    loading: 'Loading',
  };

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined && text !== null) element.textContent = String(text);
    return element;
  }

  function append(parent) {
    for (let index = 1; index < arguments.length; index += 1) {
      const child = arguments[index];
      if (child) parent.appendChild(child);
    }
    return parent;
  }

  function safeObject(value) {
    return value && typeof value === 'object' && !Array.isArray(value) ? value : {};
  }

  function safeArray(value) {
    return Array.isArray(value) ? value : [];
  }

  function titleCase(value) {
    return String(value || '')
      .replace(/[_-]+/g, ' ')
      .replace(/\b\w/g, function (letter) { return letter.toUpperCase(); });
  }

  function formatDate(value) {
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return new Intl.DateTimeFormat(undefined, {
      month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
    }).format(date);
  }

  function statusTone(value) {
    const status = String(value || 'unknown').toLowerCase();
    if (['healthy', 'active', 'running', 'open', 'ready'].includes(status)) return 'good';
    if (['degraded', 'warning', 'sleeping', 'disabled', 'discovered'].includes(status)) return 'warn';
    if (['unavailable', 'unhealthy', 'error', 'incompatible', 'failed'].includes(status)) return 'bad';
    if (['loading', 'opening', 'updating', 'thinking', 'listening', 'speaking'].includes(status)) return 'live';
    return 'neutral';
  }

  function badge(value, label) {
    const normalized = String(value || 'unknown').toLowerCase();
    const element = node('span', 'aegis-badge is-' + statusTone(normalized));
    element.dataset.status = normalized;
    append(element, node('span', 'aegis-badge-dot'), node('span', '', label || HEALTH_LABELS[normalized] || titleCase(normalized)));
    return element;
  }

  function iconMark(text) {
    const mark = node('span', 'aegis-icon-mark', text);
    mark.setAttribute('aria-hidden', 'true');
    return mark;
  }

  function sectionHeading(kicker, title, trailing) {
    const header = node('div', 'aegis-section-heading');
    const copy = node('div', 'aegis-section-copy');
    append(copy, node('div', 'aegis-kicker', kicker), node('h3', 'aegis-section-title', title));
    append(header, copy, trailing);
    return header;
  }

  function panelHeader(type, eyebrow, summary) {
    const header = node('header', 'aegis-panel-header');
    const copy = node('div', 'aegis-panel-header-copy');
    append(copy,
      node('div', 'aegis-kicker', eyebrow),
      node('h2', 'aegis-panel-title', PANEL_TITLES[type] || titleCase(type)),
      summary ? node('p', 'aegis-panel-summary', summary) : null
    );
    append(header, copy);
    return header;
  }

  function metric(label, value, tone) {
    const card = node('div', 'aegis-metric' + (tone ? ' is-' + tone : ''));
    append(card, node('span', 'aegis-metric-label', label), node('strong', 'aegis-metric-value', value));
    return card;
  }

  function rawDetails(data) {
    const details = node('details', 'aegis-raw-details');
    const summary = node('summary', 'aegis-raw-summary', 'Technical details');
    const pre = node('pre', 'aegis-raw-data');
    try {
      pre.textContent = JSON.stringify(data, null, 2);
    } catch (error) {
      pre.textContent = String(data);
    }
    append(details, summary, pre);
    return details;
  }

  function messageState(kind, title, copy) {
    const state = node('div', 'aegis-message-state is-' + kind);
    const glyphs = { loading: '◌', empty: '◇', error: '!' };
    append(state,
      iconMark(glyphs[kind] || '·'),
      node('h3', 'aegis-message-title', title),
      node('p', 'aegis-message-copy', copy)
    );
    if (kind === 'loading') {
      const skeleton = node('div', 'aegis-skeleton-stack');
      append(skeleton, node('i', 'aegis-skeleton'), node('i', 'aegis-skeleton'), node('i', 'aegis-skeleton'));
      state.appendChild(skeleton);
    }
    return state;
  }

  function isLoading(data) {
    if (data === undefined || data === null) return true;
    return !Array.isArray(data) && typeof data === 'object' && data.status === 'loading' && Object.keys(data).length <= 2;
  }

  function getError(data) {
    if (!data || typeof data !== 'object' || Array.isArray(data)) return '';
    return typeof data.error === 'string' ? data.error : '';
  }

  function renderDiagnostics(container, value) {
    const data = safeObject(value);
    const report = safeObject(data.self_check);
    const checks = safeArray(report.checks);
    const reportStatus = report.status || (checks.length ? 'unknown' : 'not_run');
    const healthyCount = checks.filter(function (check) { return check && check.status === 'healthy'; }).length;

    append(container, panelHeader('diagnostics', 'Aegis / runtime intelligence', 'Live runtime posture and the latest bounded self-check.'));

    const overview = node('section', 'aegis-hero-card');
    const heroCopy = node('div', 'aegis-hero-copy');
    append(heroCopy,
      node('div', 'aegis-kicker', 'Overall posture'),
      node('div', 'aegis-hero-status', reportStatus === 'not_run' ? 'Awaiting self-check' : titleCase(reportStatus)),
      node('p', 'aegis-hero-description', checks.length ? healthyCount + ' of ' + checks.length + ' checks report healthy.' : 'Runtime telemetry is available. Run a self-check for subsystem evidence.')
    );
    append(overview, iconMark(reportStatus === 'healthy' ? '✓' : reportStatus === 'not_run' ? '◌' : '!'), heroCopy, badge(reportStatus, reportStatus === 'not_run' ? 'Not run' : null));
    container.appendChild(overview);

    const runtime = node('section', 'aegis-section');
    append(runtime, sectionHeading('Current session', 'Runtime state'));
    const metrics = node('div', 'aegis-metric-grid');
    append(metrics,
      metric('Lifecycle', titleCase(data.lifecycle || data.runtime || 'unavailable'), statusTone(data.lifecycle || data.runtime)),
      metric('Voice', titleCase(data.voice || 'unknown'), statusTone(data.voice)),
      metric('Vision', titleCase(data.vision || 'unknown'), statusTone(data.vision)),
      metric('Task', titleCase(data.task || 'idle'), statusTone(data.task)),
      metric('Interface', titleCase(data.ui_mode || 'unknown')),
      metric('Project', data.active_project || 'No active project')
    );
    append(runtime, metrics);
    container.appendChild(runtime);

    const checksSection = node('section', 'aegis-section');
    append(checksSection, sectionHeading('Subsystem evidence', 'Health checks', checks.length ? badge(reportStatus) : null));
    if (!checks.length) {
      checksSection.appendChild(messageState('empty', 'No self-check yet', 'Ask JARVIS to run the system self-check, then reopen this panel.'));
    } else {
      const list = node('div', 'aegis-check-list');
      checks.forEach(function (rawCheck) {
        const check = safeObject(rawCheck);
        const card = node('article', 'aegis-check-card is-' + statusTone(check.status));
        const top = node('div', 'aegis-check-top');
        const heading = node('div', 'aegis-check-heading');
        append(heading, node('h4', 'aegis-card-title', check.title || titleCase(check.id || 'Check')), node('p', 'aegis-card-copy', check.summary || 'No summary was supplied.'));
        append(top, heading, badge(check.status));
        append(card, top);
        if (check.reason) card.appendChild(node('p', 'aegis-reason', check.reason));
        const remediation = safeArray(check.remediation);
        if (remediation.length) {
          const actions = node('ul', 'aegis-remediation');
          remediation.forEach(function (item) { actions.appendChild(node('li', '', item)); });
          card.appendChild(actions);
        }
        if (Number.isFinite(Number(check.duration_ms))) {
          card.appendChild(node('div', 'aegis-card-meta', Number(check.duration_ms).toFixed(0) + ' ms'));
        }
        if (check.evidence && Object.keys(safeObject(check.evidence)).length) card.appendChild(rawDetails(check.evidence));
        list.appendChild(card);
      });
      checksSection.appendChild(list);
    }
    append(container, checksSection, rawDetails(value));
  }

  function memoryKindLabel(kind) {
    const labels = {
      conversation: 'Conversation', session_summary: 'Session summary', preference: 'Preference',
      project: 'Project', procedure: 'Procedure', correction: 'Correction', candidate: 'Candidate', fact: 'Fact',
    };
    return labels[kind] || titleCase(kind || 'memory');
  }

  function renderMemory(container, value) {
    const items = safeArray(value);
    const counts = {};
    items.forEach(function (item) {
      const kind = safeObject(item).kind || 'other';
      counts[kind] = (counts[kind] || 0) + 1;
    });

    append(container, panelHeader('memory', 'Continuity / local recall', 'Recent durable context retained by JARVIS.'));
    const stats = node('div', 'aegis-metric-grid is-compact');
    append(stats,
      metric('Visible records', items.length),
      metric('Categories', Object.keys(counts).length),
      metric('Projects', counts.project || 0),
      metric('Preferences', counts.preference || 0)
    );
    container.appendChild(stats);

    const section = node('section', 'aegis-section');
    append(section, sectionHeading('Most recent first', 'Memory stream', badge('active', items.length + ' local')));
    if (!items.length) {
      section.appendChild(messageState('empty', 'Continuity is clear', 'No saved memory records are available yet. Ask JARVIS to remember a preference or project.'));
    } else {
      const list = node('div', 'aegis-memory-list');
      items.forEach(function (rawItem) {
        const item = safeObject(rawItem);
        const card = node('article', 'aegis-memory-card');
        const rail = node('div', 'aegis-memory-rail');
        rail.appendChild(iconMark((memoryKindLabel(item.kind).charAt(0) || 'M').toUpperCase()));
        const content = node('div', 'aegis-memory-content');
        const top = node('div', 'aegis-card-row');
        append(top, badge(item.kind || 'unknown', memoryKindLabel(item.kind)), item.created_at ? node('time', 'aegis-card-meta', formatDate(item.created_at)) : null);
        append(content,
          top,
          node('h4', 'aegis-card-title', item.title || 'Untitled memory'),
          node('p', 'aegis-card-copy', item.content || 'No content was supplied.'),
          item.source ? node('div', 'aegis-card-meta', 'Source: ' + item.source) : null
        );
        append(card, rail, content);
        list.appendChild(card);
      });
      section.appendChild(list);
    }
    append(container, section, rawDetails(value));
  }

  function pluginDisplayName(plugin) {
    return plugin.name || String(plugin.id || 'Unknown plugin').split('.').pop().replace(/[-_]/g, ' ');
  }

  function renderPlugins(container, value) {
    const plugins = safeArray(value);
    const active = plugins.filter(function (item) { return safeObject(item).state === 'active'; }).length;
    const faults = plugins.filter(function (item) {
      const plugin = safeObject(item);
      return ['error', 'incompatible'].includes(plugin.state) || ['unhealthy', 'degraded'].includes(plugin.health);
    }).length;

    append(container, panelHeader('plugins', 'Extensions / trust boundary', 'Discovered local extensions and their declared access.'));
    const stats = node('div', 'aegis-metric-grid is-compact');
    append(stats, metric('Discovered', plugins.length), metric('Active', active, 'good'), metric('Attention', faults, faults ? 'bad' : 'good'));
    container.appendChild(stats);

    const section = node('section', 'aegis-section');
    append(section, sectionHeading('Installed capability', 'Plugin inventory'));
    if (!plugins.length) {
      section.appendChild(messageState('empty', 'No plugins discovered', 'Place a compatible local plugin in the configured plugin directory, then refresh discovery.'));
    } else {
      const grid = node('div', 'aegis-plugin-grid');
      plugins.forEach(function (rawPlugin) {
        const plugin = safeObject(rawPlugin);
        const card = node('article', 'aegis-plugin-card is-' + statusTone(plugin.health || plugin.state));
        const top = node('div', 'aegis-plugin-top');
        const identity = node('div', 'aegis-plugin-identity');
        const monogram = (pluginDisplayName(plugin).match(/[A-Za-z0-9]/) || ['P'])[0].toUpperCase();
        const identityCopy = node('div');
        append(identityCopy, node('h4', 'aegis-card-title', titleCase(pluginDisplayName(plugin))), node('div', 'aegis-card-meta', plugin.id || 'Unknown identifier'));
        append(identity, iconMark(monogram), identityCopy);
        append(top, identity, badge(plugin.health || 'unknown'));
        append(card, top);
        if (plugin.description) card.appendChild(node('p', 'aegis-card-copy', plugin.description));
        const meta = node('div', 'aegis-plugin-meta');
        append(meta, metric('Version', plugin.version || '—'), metric('Lifecycle', titleCase(plugin.state || 'unknown'), statusTone(plugin.state)));
        card.appendChild(meta);
        const permissions = safeArray(plugin.permissions);
        const permissionSection = node('div', 'aegis-permissions');
        permissionSection.appendChild(node('div', 'aegis-kicker', 'Declared permissions'));
        const chips = node('div', 'aegis-chip-row');
        if (!permissions.length) {
          chips.appendChild(node('span', 'aegis-chip is-safe', 'No elevated access'));
        } else {
          permissions.forEach(function (permission) { chips.appendChild(node('span', 'aegis-chip', titleCase(permission))); });
        }
        append(permissionSection, chips);
        card.appendChild(permissionSection);
        if (plugin.last_error) card.appendChild(node('p', 'aegis-reason', plugin.last_error));
        if (plugin.author || plugin.health_message) card.appendChild(node('div', 'aegis-card-meta', [plugin.author, plugin.health_message].filter(Boolean).join(' · ')));
        grid.appendChild(card);
      });
      section.appendChild(grid);
    }
    append(container, section, rawDetails(value));
  }

  function settingRow(label, description, control) {
    const row = node('div', 'aegis-setting-row');
    const copy = node('div', 'aegis-setting-copy');
    append(copy, node('div', 'aegis-setting-label', label), node('p', 'aegis-card-copy', description));
    append(row, copy, control);
    return row;
  }

  function valuePill(value) {
    return node('span', 'aegis-value-pill', String(value));
  }

  function renderSettings(container, value) {
    const settings = safeObject(value);
    append(container, panelHeader('settings', 'Interface / personal configuration', 'Current visual, motion, monitor, and orb preferences.'));

    const appearance = node('section', 'aegis-section');
    append(appearance, sectionHeading('Visual system', 'Appearance'));
    const appearanceRows = node('div', 'aegis-settings-list');
    append(appearanceRows,
      settingRow('Theme', 'Surface contrast and interface color system.', valuePill(titleCase(settings.theme || 'hud-dark'))),
      settingRow('Reduced motion', 'Minimizes decorative movement and animated transitions.', badge(settings.reduced_motion ? 'active' : 'disabled', settings.reduced_motion ? 'On' : 'Off')),
      settingRow('Animation intensity', 'Scales ambient energy and motion effects.', valuePill(Math.round(Number(settings.animation_intensity === undefined ? 1 : settings.animation_intensity) * 100) + '%'))
    );
    append(appearance, appearanceRows);

    const orb = node('section', 'aegis-section');
    append(orb, sectionHeading('Presence', 'Orb and placement'));
    const orbRows = node('div', 'aegis-settings-list');
    append(orbRows,
      settingRow('Orb size', 'Diameter of the compact JARVIS presence.', valuePill((settings.orb_size || 300) + ' px')),
      settingRow('Orb corner', 'Preferred anchor when the interface is compact.', valuePill(titleCase(settings.orb_corner || 'bottom-right'))),
      settingRow('Dashboard monitor', 'Display used by the full command center.', valuePill(titleCase(settings.dashboard_monitor || 'primary'))),
      settingRow('Widget monitor', 'Default display for detached widgets.', valuePill(titleCase(settings.widget_monitor || 'primary')))
    );
    append(orb, orbRows);
    append(container, appearance, orb, rawDetails(value));
  }

  function render(container, type, data) {
    if (!container || typeof container.replaceChildren !== 'function') return false;
    container.replaceChildren();
    container.classList.add('aegis-panel');
    container.dataset.panelType = type;

    if (!Object.prototype.hasOwnProperty.call(PANEL_TITLES, type)) {
      container.appendChild(messageState('error', 'Unsupported panel', 'JARVIS does not recognize the requested panel type.'));
      return false;
    }
    if (isLoading(data)) {
      container.appendChild(messageState('loading', 'Synchronizing ' + PANEL_TITLES[type].toLowerCase(), 'JARVIS is collecting the latest local state.'));
      return true;
    }
    const error = getError(data);
    if (error) {
      append(container, messageState('error', 'Panel unavailable', error), rawDetails(data));
      return true;
    }

    try {
      if (type === 'diagnostics') renderDiagnostics(container, data);
      else if (type === 'memory') renderMemory(container, data);
      else if (type === 'plugins') renderPlugins(container, data);
      else if (type === 'settings') renderSettings(container, data);
      return true;
    } catch (error_) {
      container.replaceChildren(messageState('error', 'Panel could not be rendered', error_ && error_.message ? error_.message : 'The data shape was not recognized.'));
      return false;
    }
  }

  window.AegisPanels = Object.freeze({ render: render });
}());
