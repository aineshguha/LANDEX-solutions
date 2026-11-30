import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const source = readFileSync(new URL('../../dist/cad-motion.js', import.meta.url), 'utf8');

class Element extends EventTarget {
  constructor(tag) {
    super();
    this.tag = tag;
    this.children = [];
    this.attributes = new Map();
    this.capturedPointers = new Set();
    this.classes = new Set();
    this.classList = {
      add: name => this.classes.add(name),
      remove: name => this.classes.delete(name),
    };
  }

  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  closest() { return null; }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.get(name); }
  setPointerCapture(id) { this.capturedPointers.add(id); }
  hasPointerCapture(id) { return this.capturedPointers.has(id); }
  releasePointerCapture(id) { this.capturedPointers.delete(id); }
  emit(name, properties) {
    this.dispatchEvent(Object.assign(new Event(name, { cancelable: true }), properties));
  }

  find(predicate) {
    if (predicate(this)) return this;
    for (const child of this.children) {
      const match = child.find(predicate);
      if (match) return match;
    }
  }
}

const wheels = { clip: 'drivetrain-wheels', label: 'Wheels', min: -180, max: 180, initial: 0, duration: 1 };
const base = { clip: 'arm-base', label: 'Base', min: -20, max: 20, initial: 0, duration: 1 };
const elbow = { clip: 'arm-elbow', label: 'Elbow', min: -15, max: 15, initial: 0, duration: 1 };

function harness(overrides = {}) {
  const panel = new Element('section');
  const viewport = new Element('div');
  const viewer = new Element('model-viewer');
  viewport.append(viewer);
  viewer.loaded = false;
  viewer.modelIsVisible = true;
  viewer.setAttribute('src', 'full.glb');
  viewer.availableAnimations = [wheels.clip, base.clip, elbow.clip];
  const appended = [];
  viewer.appendAnimation = (clip, options) => appended.push({ clip, ...options });
  const frames = new Map();
  let nextFrame = 0;
  let pauses = 0;
  viewer.pause = () => pauses++;
  const context = vm.createContext({
    document: { createElement: tag => new Element(tag) },
    window: {},
    requestAnimationFrame: callback => {
      frames.set(++nextFrame, callback);
      return nextFrame;
    },
    cancelAnimationFrame: id => frames.delete(id),
  });
  vm.runInContext(source, context, { filename: 'dist/cad-motion.js' });
  const controller = context.window.LandexMotion.mount({
    viewer, panel, viewport,
    initialMode: 'whole',
    models: { drivetrain: [wheels], arm: [base, elbow], whole: [wheels, base, elbow] },
    ...overrides,
  });
  function input(label) {
    const id = panel.find(node => node.tag === 'label' && node.textContent === label).htmlFor;
    return panel.find(node => node.id === id);
  }
  function load(url = viewer.getAttribute('src')) {
    viewer.loaded = true;
    viewer.emit('load', { detail: { url } });
  }
  function nextRenderFrame() {
    for (const [id, callback] of [...frames]) {
      if (frames.delete(id)) callback();
    }
  }
  return { panel, viewport, viewer, controller, appended, input, load, nextRenderFrame, pauses: () => pauses };
}

test('only current model tracks enable sliders and disjoint control changes retain each pose', () => {
  const h = harness();
  assert.equal(h.input('Base').disabled, true);
  h.load('stale.glb');
  assert.equal(h.input('Base').disabled, true);
  assert.equal(h.appended.length, 0);
  h.load();
  assert.equal(h.input('Wheels').disabled, false);
  assert.equal(h.input('Base').disabled, false);
  assert.equal(h.input('Elbow').disabled, false);

  h.appended.length = 0;
  h.input('Base').value = '10';
  h.input('Base').emit('input');
  h.input('Elbow').value = '-5';
  h.input('Elbow').emit('input');
  assert.deepEqual(h.appended.map(action => action.clip), [base.clip, elbow.clip]);
  assert.equal(h.appended[0].time, .75);
  assert.equal(h.appended[1].time, 1 / 3);
  assert.ok(h.appended.every(action => action.timeScale === 0 && action.weight === 1));
  assert.equal(h.input('Base').value, '10');
  assert.equal(h.input('Base').getAttribute('aria-valuetext'), '10 degrees');

  const originalInput = h.input('Base');
  h.controller.setMode('whole');
  assert.equal(h.input('Base'), originalInput);
  assert.equal(h.input('Base').value, '10');

  h.panel.find(node => node.textContent === 'Reset pose').emit('click');
  assert.ok(h.appended.slice(-3).every(action => action.time === .5));
  assert.equal(h.input('Base').value, '0');
  assert.equal(h.input('Elbow').value, '0');
});

test('reloads disable controls, preserve prior pose, and pause only after a visible render', () => {
  const h = harness();
  h.load();
  h.input('Base').value = '20';
  h.input('Base').emit('input');
  assert.ok(h.appended.at(-1).time > .999 && h.appended.at(-1).time < 1, 'clip endpoint must not loop back');
  h.controller.beginLoad();
  assert.equal(h.input('Base').disabled, true);
  h.nextRenderFrame();
  h.nextRenderFrame();
  assert.equal(h.pauses(), 0, 'a loading source must cancel pending pause');

  h.viewer.modelIsVisible = false;
  h.load();
  assert.equal(h.input('Base').value, '20');
  h.nextRenderFrame();
  h.nextRenderFrame();
  assert.equal(h.pauses(), 0);
  h.viewer.modelIsVisible = true;
  h.viewer.emit('model-visibility', { detail: { visible: true } });
  h.nextRenderFrame();
  assert.equal(h.pauses(), 0);
  h.nextRenderFrame();
  assert.equal(h.pauses(), 1);
});

test('pointer drag moves the selected part and Orbit relinquishes pointer control', () => {
  const h = harness();
  h.load();
  const overlay = h.viewport.find(node => node.className === 'cad-motion-overlay');
  h.input('Elbow').emit('focus');
  h.panel.find(node => node.textContent === 'Drag selected part').emit('click');
  assert.equal(overlay.hidden, false);
  assert.match(overlay.children[0].textContent, /Elbow/);
  h.appended.length = 0;
  overlay.emit('pointerdown', { isPrimary: true, button: 0, pointerId: 9, clientX: 100 });
  overlay.emit('pointermove', { pointerId: 9, clientX: 182 });
  assert.equal(h.appended.length, 1);
  assert.equal(h.appended[0].clip, elbow.clip);
  assert.equal(h.input('Elbow').value, '10');
  assert.equal(h.input('Base').value, '0');

  h.panel.find(node => node.textContent === 'Orbit').emit('click');
  assert.equal(overlay.hidden, true);
  assert.equal(overlay.hasPointerCapture(9), false);
  overlay.emit('pointermove', { pointerId: 9, clientX: 240 });
  assert.equal(h.appended.length, 1);
});
