import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

// Source-level regression tests, not a browser or model-viewer emulator.
// These stubs execute the application's registered event handlers and check
// observable UI state. Root's browser checks cover layout and real focus/3D.
const appSource = readFileSync(new URL('../../dist/app.js', import.meta.url), 'utf8');

function createHarness({reducedMotion=false}={}) {
  let document;
  class Element {
    constructor(attrs = {}) {
      this.attrs = { ...attrs };
      this.dataset = {};
      this.style = {};
      this.hidden = false;
      this.inert = false;
      this.children = [];
      this.parentElement = null;
      this.listeners = new Map();
      this.classSet = new Set();
      this.sourceWrites = 0;
      this.firstElementChild = { textContent: '' };
      this.lastElementChild = { textContent: '' };
      this.classList = {
        add: (...names) => names.forEach(name => this.classSet.add(name)),
        remove: (...names) => names.forEach(name => this.classSet.delete(name)),
        contains: name => this.classSet.has(name),
        toggle: (name, force = !this.classSet.has(name)) => {
          force ? this.classSet.add(name) : this.classSet.delete(name);
          return force;
        },
      };
    }
    getClientRects() { return this.hidden ? [] : [{}]; }
    get src() { return this.getAttribute('src'); }
    set src(value) { this.setAttribute('src', value); }
    setAttribute(name, value) {
      this.attrs[name] = String(value);
      if (name === 'src') this.sourceWrites += 1;
      if (name === 'hidden') this.hidden = true;
      if (name === 'inert') this.inert = true;
    }
    getAttribute(name) { return this.attrs[name] ?? null; }
    hasAttribute(name) { return Object.hasOwn(this.attrs, name); }
    removeAttribute(name) {
      delete this.attrs[name];
      if (name === 'hidden') this.hidden = false;
      if (name === 'inert') this.inert = false;
    }
    addEventListener(type, callback) {
      const callbacks = this.listeners.get(type) ?? [];
      callbacks.push(callback);
      this.listeners.set(type, callbacks);
    }
    emit(type, extra = {}) {
      const event = {
        type, target: this, currentTarget: this, defaultPrevented: false,
        preventDefault() { this.defaultPrevented = true; },
        stopPropagation() {},
        ...extra,
      };
      (this.listeners.get(type) ?? []).forEach(callback => callback(event));
      return event;
    }
    contains(other) {
      for (let item = other; item; item = item.parentElement) {
        if (item === this) return true;
      }
      return false;
    }
    focus() {
      for (let item = this; item; item = item.parentElement) {
        if (item.hidden || item.inert) return;
      }
      document.activeElement = this;
    }
    append(child) {
      if (typeof child === 'object') child.parentElement = this;
      this.children.push(child);
    }
    replaceChildren(...children) {
      this.children = [];
      children.forEach(child => this.append(child));
    }
    querySelectorAll() { return this.focusableChildren ?? []; }
  }

  const selectors = [
    '.menu-toggle', '#navigation', '#cad-model', '#hero-model',
    '#rotate-toggle', '#rotation-label', '#fullscreen-toggle',
    '#viewer-shell', '#cad-module-panel', '#cad-model-notes',
    '#whole-robot-coming', '#cad-source-link', '.viewer-loading',
    '#cad-model-name', '#cad-snapshot-note', '#cad-download',
    '#viewer-error', '#cad-retry', '.model-loading', 'header', 'main', 'footer',
  ];
  const nodes = Object.fromEntries(selectors.map(selector => [selector, new Element()]));
  const menu = nodes['.menu-toggle'];
  const nav = nodes['#navigation'];
  const navLink = new Element();
  nav.append(navLink);
  nav.focusableChildren = [navLink];
  menu.setAttribute('aria-expanded', 'false');
  nodes['#cad-model'].attrs.src = 'assets/atcr1-chassis.glb';
  nodes['#cad-model'].autoRotate = true;
  nodes['#viewer-error'].hidden = true;
  nodes['#whole-robot-coming'].hidden = true;

  const modelTabs = ['drivetrain', 'arm', 'whole'].map(key => {
    const tab = new Element();
    tab.dataset.cad = key;
    tab.id = `cad-tab-${key}`;
    return tab;
  });
  const orbitButtons = Array.from({ length: 4 }, () => new Element());
  const shell = nodes['#viewer-shell'];
  const panel = nodes['#cad-module-panel'];
  const model = nodes['#cad-model'];
  shell.focusableChildren = [
    nodes['#rotate-toggle'], nodes['#fullscreen-toggle'], model, ...orbitButtons,
  ];
  shell.focusableChildren.forEach(child => shell.append(child));
  panel.append(shell);
  nodes.main.append(panel);
  nodes.header.append(menu);
  nodes.header.append(nav);
  modelTabs.forEach(tab => { tab.parentElement = nodes.main; });

  const documentListeners = new Map();
  const body = new Element();
  body.append(nodes.header);
  body.append(nodes.main);
  body.append(nodes.footer);
  document = {
    body,
    activeElement: body,
    querySelector: selector => nodes[selector] ?? null,
    querySelectorAll: selector => {
      if (selector === '[data-cad]') return modelTabs;
      if (selector === '[data-orbit]') return orbitButtons;
      if (selector === 'body > *') return body.children;
      return [];
    },
    addEventListener(type, callback) {
      const callbacks = documentListeners.get(type) ?? [];
      callbacks.push(callback);
      documentListeners.set(type, callbacks);
    },
    createTextNode: text => String(text),
    createElement: () => new Element(),
  };
  const context = vm.createContext({
    document,
    matchMedia: () => ({ matches: reducedMotion, addEventListener() {} }),
    window: {},
    console,
  });
  vm.runInContext(appSource, context, { filename: 'dist/app.js' });

  function keydown(key, extra = {}) {
    const event = {
      key, target: document.activeElement, shiftKey: false, defaultPrevented: false,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() {}, ...extra,
    };
    (documentListeners.get('keydown') ?? []).forEach(callback => callback(event));
    return event;
  }
  return { nodes, modelTabs, menu, nav, navLink, shell, model, document, keydown };
}

test('a failed current CAD model keeps its fallback or starts an actual retry on reselection', () => {
  const { nodes, model, modelTabs } = createHarness();
  model.emit('error', { detail: { type: 'loadfailure' } });
  assert.equal(nodes['#viewer-error'].hidden, false, 'fixture must begin with visible error fallback');
  const previousSource = model.getAttribute('src');
  modelTabs[0].emit('click');
  const fallbackVisible = !nodes['#viewer-error'].hidden;
  const retryInProgress = model.getAttribute('src') !== previousSource
    && !nodes['.viewer-loading'].classList.contains('hide');
  assert.ok(fallbackVisible || retryInProgress,
    'same-source reselection must retain recovery links or retry with loading feedback');
});

test('switching an expanded viewer to Whole Robot restores scrolling and clears expanded state', () => {
  const { nodes, document, modelTabs, shell } = createHarness();
  nodes['#fullscreen-toggle'].emit('click');
  assert.equal(shell.classList.contains('is-expanded'), true, 'fixture must begin expanded');
  modelTabs[2].emit('click');
  assert.equal(nodes['#whole-robot-coming'].hidden, false, 'Whole Robot placeholder should be visible');
  assert.equal(shell.hidden, true, 'CAD viewer should be hidden on Whole Robot');
  assert.notEqual(document.body.style.overflow, 'hidden', 'hidden viewer must not leave body scroll-locked');
  assert.equal(shell.classList.contains('is-expanded'), false, 'hidden viewer must not retain expanded state');
});

test('Escape from a navigation link restores keyboard focus to the responsive menu trigger', () => {
  const { document, menu, navLink, keydown } = createHarness();
  menu.emit('click');
  assert.equal(menu.getAttribute('aria-expanded'), 'true');
  navLink.focus();
  keydown('Escape');
  assert.equal(menu.getAttribute('aria-expanded'), 'false');
  assert.ok(document.activeElement === menu, 'dismissing navigation must not leave focus on a hidden link');
});

test('expanded viewer wraps forward and reverse Tab at its visible focus boundaries', () => {
  const { nodes, document, shell, keydown } = createHarness();
  nodes['#fullscreen-toggle'].emit('click');
  const first = shell.focusableChildren[0];
  const last = shell.focusableChildren.at(-1);
  last.focus();
  const forward = keydown('Tab');
  assert.equal(forward.defaultPrevented, true, 'last control must intercept forward Tab');
  assert.ok(document.activeElement === first, 'forward Tab must wrap to the first viewer control');
  const reverse = keydown('Tab', { shiftKey: true });
  assert.equal(reverse.defaultPrevented, true, 'first control must intercept reverse Tab');
  assert.ok(document.activeElement === last, 'reverse Tab must wrap to the last viewer control');
  nodes['#fullscreen-toggle'].focus();
  assert.equal(keydown('Tab').defaultPrevented, false, 'ordinary interior Tab movement remains native');
});

test('closing the viewer restores prior background inert states, body scrolling and focus', () => {
  const { nodes, document, shell, keydown } = createHarness();
  document.body.style.overflow = 'auto';
  nodes.footer.inert = true;
  nodes['#fullscreen-toggle'].emit('click');
  assert.equal(nodes.header.inert, true, 'background header must be inert while viewer is expanded');
  assert.equal(nodes.footer.inert, true);
  assert.equal(shell.getAttribute('role'), 'dialog');
  assert.equal(shell.getAttribute('aria-modal'), 'true');
  keydown('Escape');
  assert.equal(nodes.header.inert, false, 'originally active background must be restored');
  assert.equal(nodes.footer.inert, true, 'pre-existing inert state must be preserved');
  assert.equal(document.body.style.overflow, 'auto', 'previous scroll setting must be preserved');
  assert.equal(shell.getAttribute('role'), null, 'inline viewer must not retain dialog semantics');
  assert.equal(shell.getAttribute('aria-modal'), null);
  assert.ok(document.activeElement === nodes['#fullscreen-toggle'], 'Escape restores visible viewer trigger focus');
});

test('explicit model Retry requests a fresh source and successful load clears failure feedback', () => {
  const { nodes, model, modelTabs, shell } = createHarness();
  modelTabs[1].emit('click');
  const selectedSource = model.getAttribute('src');
  model.emit('error', { detail: { type: 'loadfailure' } });
  assert.equal(nodes['#viewer-error'].hidden, false);
  nodes['#cad-retry'].emit('click');
  const retrySource = model.getAttribute('src');
  assert.notEqual(retrySource, selectedSource, 'Retry must request a different source URL');
  assert.equal(retrySource.split('?')[0], selectedSource.split('?')[0], 'Retry must keep the selected robot system');
  assert.equal(shell.getAttribute('aria-busy'), 'true');
  assert.equal(nodes['.viewer-loading'].classList.contains('hide'), false);
  model.emit('load');
  assert.equal(shell.getAttribute('aria-busy'), 'false');
  assert.equal(nodes['#viewer-error'].hidden, true, 'successful load clears stale failure feedback');
  assert.equal(nodes['.viewer-loading'].classList.contains('hide'), true);
  const completedWrites = model.sourceWrites;
  modelTabs[1].emit('click');
  assert.equal(model.sourceWrites, completedWrites, 'healthy current model should not reload on reselection');
});

test('hero model failure replaces the loading poster with an actionable fallback message', () => {
  const { nodes } = createHarness();
  nodes['.model-loading'].textContent = 'Loading chassis model…';
  nodes['#hero-model'].emit('error', { detail: { type: 'loadfailure' } });
  const message = nodes['.model-loading'].textContent;
  assert.match(message, /unavailable/i, 'poster must identify the failed preview');
  assert.match(message, /CAD section/i, 'poster must point visitors to the usable CAD area');
  assert.doesNotMatch(message, /^Loading/i, 'failed preview must not remain indefinitely loading');
});


test('preferring reduced motion disables default model rotation', () => {
  const { nodes, model } = createHarness({reducedMotion:true});
  assert.equal(model.autoRotate, false);
  assert.equal(nodes['#rotate-toggle'].getAttribute('aria-pressed'), 'false');
});

test('retrying in expanded view retains the dialog and focus containment', () => {
  const { nodes, model, shell, document } = createHarness();
  nodes['#fullscreen-toggle'].emit('click');
  model.emit('error');
  const previousSource=model.getAttribute('src');
  nodes['#cad-retry'].emit('click');
  assert.equal(shell.getAttribute('aria-modal'), 'true');
  assert.equal(document.body.style.overflow, 'hidden');
  assert.equal(document.activeElement, nodes['#rotate-toggle']);
  assert.notEqual(model.getAttribute('src'), previousSource);
});
