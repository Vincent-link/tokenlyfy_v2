import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import ts from 'typescript';

// Minimal deterministic hook renderer for isolated card interactions. All wallet,
// network and browser providers are injected; no real signer or API is reachable.
export async function componentHarness(file, exportName, imports, initialProps, browser, localModules = []) {
  const slots = [];
  let cursor = 0, dirty = true, props = initialProps, tree, queued = [];
  const React = {
    memo: (component) => component,
    forwardRef: (component) => component,
    createContext: (defaultValue) => ({ _currentValue: defaultValue, Provider: ({ value, children }) => { void value; return children; } }),
    useContext: (context) => context._currentValue,
    useImperativeHandle: () => {},
    useRef: (initial) => {
      const index = cursor++;
      return slots[index] ??= { current: initial };
    },
    useState: (initial) => {
      const index = cursor++;
      if (!slots[index]) slots[index] = { value: typeof initial === 'function' ? initial() : initial };
      return [slots[index].value, (value) => {
        const next = typeof value === 'function' ? value(slots[index].value) : value;
        if (!Object.is(next, slots[index].value)) { slots[index].value = next; dirty = true; }
      }];
    },
    useReducer: (reducer, initial, init) => {
      const [value, setValue] = React.useState(() => init ? init(initial) : initial);
      return [value, (action) => setValue((previous) => reducer(previous, action))];
    },
    useMemo: (factory, deps) => {
      const index = cursor++;
      if (!slots[index] || !deps || deps.some((value, i) => !Object.is(value, slots[index].deps?.[i]))) {
        slots[index] = { value: factory(), deps };
      }
      return slots[index].value;
    },
    useCallback: (callback, deps) => React.useMemo(() => callback, deps),
    useEffect: (effect, deps) => {
      const index = cursor++;
      const previous = slots[index];
      if (!previous || !deps || deps.some((value, i) => !Object.is(value, previous.deps?.[i]))) {
        queued.push(() => {
          previous?.cleanup?.();
          slots[index] = { deps, cleanup: effect() };
        });
      }
    },
  };
  // Extracted views are stateless; evaluate them so journey assertions still
  // exercise the rendered buttons and the real controller. All effects remain
  // in the controller, using this same deterministic hook scheduler.
  const jsx = (type, props) => typeof type === 'function'
    ? type(props || {}) : ({ type, props: props || {} });
  const key = (name, parent) => name.startsWith('.') ? new URL(name, parent).href.replace(/\.tsx?$/, '') : name;
  const injected = new Map(Object.entries(imports).map(([name, value]) => [key(name, file), value]));
  const allowed = new Map([file, ...localModules].map((url) => [url.href.replace(/\.tsx?$/, ''), url]));
  const modules = new Map();
  function load(url) {
    if (modules.has(url.href)) return modules.get(url.href);
    const source = readFileSync(url, 'utf8').replaceAll('import.meta.env', '({})');
    const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2020 } }).outputText;
    const exports = {};
    modules.set(url.href, exports);
    vm.runInNewContext(compiled, {
      exports, require: (name) => {
        if (name === 'react') return React;
        if (name === 'react/jsx-runtime') return { jsx, jsxs: jsx, Fragment: 'fragment' };
        const resolved = key(name, url);
        if (injected.has(resolved)) return injected.get(resolved);
        if (allowed.has(resolved)) return load(allowed.get(resolved));
        throw new Error(`Missing isolated import ${name} from ${url.pathname}`);
      }, setTimeout: browser.setTimeout, clearTimeout: browser.clearTimeout, window: browser, localStorage: browser.localStorage,
      document: browser.document, crypto: browser.crypto, Map, Error, Date, Number, String, Boolean, Object, Array, Promise, Math, Set, AbortController, console,
    }, { filename: url.pathname });
    return exports;
  }
  const component = load(file)[exportName];
  async function flush() {
    for (let pass = 0; pass < 30; pass += 1) {
      if (dirty) { dirty = false; cursor = 0; tree = component(props, null); }
      const effects = queued; queued = [];
      for (const effect of effects) effect();
      await Promise.resolve(); await Promise.resolve();
      if (!dirty && queued.length === 0) {
        await Promise.resolve(); await Promise.resolve();
        if (!dirty) return;
      }
    }
    throw new Error('Component did not settle');
  }
  function nodes(node, result = []) {
    if (node == null || typeof node === 'boolean') return result;
    if (Array.isArray(node)) { node.forEach((child) => nodes(child, result)); return result; }
    if (typeof node === 'object') { result.push(node); nodes(node.props.children, result); }
    return result;
  }
  function text(node) {
    if (node == null || typeof node === 'boolean') return '';
    if (Array.isArray(node)) return node.map(text).join('');
    return typeof node === 'object' ? text(node.props.children) : String(node);
  }
  await flush();
  return {
    flush,
    read: () => tree,
    nodes: () => nodes(tree),
    text: () => text(tree),
    find: (predicate) => nodes(tree).find(predicate),
    button: (label) => nodes(tree).find((node) => node.type === 'button' && text(node) === label),
    async update(next) { props = { ...props, ...next }; dirty = true; await flush(); },
    async act(callback) { await callback(); await flush(); },
    unmount() { for (const slot of slots) slot?.cleanup?.(); },
  };
}
