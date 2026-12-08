"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");

const safety = require("../../static/js/form-safety.js");

class FakeEventTarget {
  constructor() {
    this.listeners = new Map();
  }

  addEventListener(name, callback) {
    const callbacks = this.listeners.get(name) || [];
    callbacks.push(callback);
    this.listeners.set(name, callbacks);
  }

  emit(name, event = {}) {
    for (const callback of [...(this.listeners.get(name) || [])]) callback(event);
  }
}

class FakeClassList {
  constructor(element, classes = "") {
    this.element = element;
    this.values = new Set(classes.split(/\s+/u).filter(Boolean));
  }

  add(value) {
    this.values.add(value);
    this.element.className = [...this.values].join(" ");
  }

  contains(value) {
    return this.values.has(value);
  }
}

function dataKey(attribute) {
  return attribute
    .slice(5)
    .replace(/-([a-z])/gu, (_match, character) => character.toUpperCase());
}

class FakeElement extends FakeEventTarget {
  constructor(tagName, options = {}) {
    super();
    this.tagName = tagName.toUpperCase();
    this.attributes = new Map();
    this.children = [];
    this.parentElement = null;
    this.dataset = {};
    this.disabled = Boolean(options.disabled);
    this.name = options.name || "";
    this.value = options.value || "";
    this.id = options.id || "";
    this.className = options.className || "";
    this.classList = new FakeClassList(this, this.className);
    this.textContent = options.textContent || "";
    this.focused = false;
    this.scrolled = false;
    if (this.id) this.attributes.set("id", this.id);
    if (this.className) this.attributes.set("class", this.className);
    for (const [name, value] of Object.entries(options.attributes || {})) {
      this.setAttribute(name, value);
    }
  }

  get firstChild() {
    return this.children[0] || null;
  }

  get previousElementSibling() {
    if (!this.parentElement) return null;
    const index = this.parentElement.children.indexOf(this);
    return index > 0 ? this.parentElement.children[index - 1] : null;
  }

  appendChild(child) {
    child.parentElement = this;
    this.children.push(child);
    return child;
  }

  insertBefore(child, reference) {
    child.parentElement = this;
    const index = reference ? this.children.indexOf(reference) : -1;
    if (index < 0) this.children.push(child);
    else this.children.splice(index, 0, child);
    return child;
  }

  setAttribute(name, value) {
    const rendered = String(value);
    this.attributes.set(name, rendered);
    if (name === "id") this.id = rendered;
    if (name === "class") {
      this.className = rendered;
      this.classList = new FakeClassList(this, rendered);
    }
    if (name.startsWith("data-")) this.dataset[dataKey(name)] = rendered;
  }

  getAttribute(name) {
    return this.attributes.has(name) ? this.attributes.get(name) : null;
  }

  hasAttribute(name) {
    return this.attributes.has(name);
  }

  removeAttribute(name) {
    this.attributes.delete(name);
    if (name.startsWith("data-")) delete this.dataset[dataKey(name)];
  }

  contains(candidate) {
    return candidate === this || this.descendants().includes(candidate);
  }

  descendants() {
    return this.children.flatMap((child) => [child, ...child.descendants()]);
  }

  matches(selector) {
    return selector.split(",").some((part) => this.matchesOne(part.trim()));
  }

  matchesOne(selector) {
    if (selector.includes(" ")) {
      const parts = selector.split(/\s+/u);
      const own = parts.pop();
      if (!this.matchesOne(own)) return false;
      let ancestor = this.parentElement;
      while (ancestor) {
        if (ancestor.matchesOne(parts.join(" "))) return true;
        ancestor = ancestor.parentElement;
      }
      return false;
    }
    const attributeMatch = selector.match(/\[([^=\]]+)(?:=['"]?([^'"\]]+)['"]?)?\]/);
    const withoutAttribute = selector.replace(/\[[^\]]+\]/gu, "");
    if (attributeMatch) {
      const [, name, expected] = attributeMatch;
      if (!this.hasAttribute(name)) return false;
      if (expected !== undefined && this.getAttribute(name) !== expected) return false;
    }
    if (withoutAttribute.startsWith(".")) {
      return this.classList.contains(withoutAttribute.slice(1));
    }
    return !withoutAttribute || this.tagName === withoutAttribute.toUpperCase();
  }

  querySelectorAll(selector) {
    return this.descendants().filter((candidate) => candidate.matches(selector));
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }

  focus() {
    this.focused = true;
  }

  scrollIntoView() {
    this.scrolled = true;
  }
}

class FakeDocument extends FakeEventTarget {
  constructor(root) {
    super();
    this.root = root;
    for (const element of [root, ...root.descendants()]) element.ownerDocument = this;
  }

  createElement(tagName) {
    const element = new FakeElement(tagName);
    element.ownerDocument = this;
    return element;
  }

  getElementById(identifier) {
    return [this.root, ...this.root.descendants()].find((item) => item.id === identifier) || null;
  }

  querySelectorAll(selector) {
    return [this.root, ...this.root.descendants()].filter((item) => item.matches(selector));
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }
}

class FakeWindow extends FakeEventTarget {
  constructor() {
    super();
    this.pending = [];
  }

  setTimeout(callback) {
    this.pending.push(callback);
  }

  flush() {
    while (this.pending.length) this.pending.shift()();
  }
}

function submissionEvent() {
  return {
    defaultPrevented: false,
    preventDefault() {
      this.defaultPrevented = true;
    },
  };
}

test("all POST forms reject duplicate submission and pageshow restores only controls locked by Care4", () => {
  const root = new FakeElement("main");
  const status = root.appendChild(
    new FakeElement("p", {id: "care4-ui-status", attributes: {role: "status"}}),
  );
  const post = root.appendChild(new FakeElement("form", {attributes: {method: "post"}}));
  const enabled = post.appendChild(
    new FakeElement("button", {attributes: {type: "submit"}}),
  );
  const alreadyDisabled = post.appendChild(
    new FakeElement("button", {attributes: {type: "submit"}, disabled: true}),
  );
  const get = root.appendChild(new FakeElement("form", {attributes: {method: "get"}}));
  get.appendChild(new FakeElement("button", {attributes: {type: "submit"}}));
  const documentObject = new FakeDocument(root);
  const browserWindow = new FakeWindow();

  safety.install(documentObject, browserWindow);
  documentObject.emit("DOMContentLoaded");
  assert.equal(post.dataset.submitSafetyBound, "true");
  assert.equal(get.dataset.submitSafetyBound, undefined);

  const first = submissionEvent();
  post.emit("submit", first);
  assert.equal(first.defaultPrevented, false);
  assert.equal(post.getAttribute("aria-busy"), "true");
  assert.equal(status.textContent, "Submitting. Please wait.");
  const duplicate = submissionEvent();
  post.emit("submit", duplicate);
  assert.equal(duplicate.defaultPrevented, true);
  assert.equal(status.textContent, "This form is already submitting. Please wait.");
  browserWindow.flush();
  assert.equal(enabled.disabled, true);
  assert.equal(enabled.getAttribute("aria-disabled"), "true");
  assert.equal(alreadyDisabled.disabled, true);
  assert.equal(alreadyDisabled.getAttribute("data-submit-lock-owned"), null);

  browserWindow.emit("pageshow", {persisted: true});
  assert.equal(post.getAttribute("aria-busy"), null);
  assert.equal(post.dataset.submitting, undefined);
  assert.equal(enabled.disabled, false);
  assert.equal(alreadyDisabled.disabled, true);
  assert.equal(status.textContent, "");
});

test("a submission canceled by another handler is immediately recoverable", () => {
  const form = new FakeElement("form", {attributes: {method: "post"}});
  const button = form.appendChild(new FakeElement("button", {attributes: {type: "submit"}}));
  const browserWindow = new FakeWindow();
  safety.bindSubmissionLock(form, browserWindow);
  form.addEventListener("submit", (event) => event.preventDefault());

  const event = submissionEvent();
  form.emit("submit", event);
  browserWindow.flush();
  assert.equal(event.defaultPrevented, true);
  assert.equal(form.dataset.submitting, undefined);
  assert.equal(form.getAttribute("aria-busy"), null);
  assert.equal(button.disabled, false);
});

test("field errors gain a focused alert summary with links while valid values remain untouched", () => {
  const root = new FakeElement("main");
  const summary = root.appendChild(new FakeElement("div", {className: "error-summary"}));
  summary.appendChild(new FakeElement("h2", {textContent: "Record not saved"}));
  const form = root.appendChild(new FakeElement("form", {attributes: {method: "post"}}));
  const field = form.appendChild(new FakeElement("div"));
  field.appendChild(
    new FakeElement("label", {
      textContent: "Display code:",
      attributes: {for: "id_display_code"},
    }),
  );
  const errorList = field.appendChild(
    new FakeElement("ul", {id: "id_display_code_error", className: "errorlist"}),
  );
  errorList.appendChild(new FakeElement("li", {textContent: "This field is required."}));
  const invalid = field.appendChild(
    new FakeElement("input", {id: "id_display_code", name: "display_code"}),
  );
  const preserved = form.appendChild(
    new FakeElement("textarea", {id: "id_note", name: "note", value: "Keep this value"}),
  );
  const documentObject = new FakeDocument(root);

  safety.enhanceErrorSummaries(documentObject);
  assert.equal(summary.getAttribute("role"), "alert");
  assert.equal(summary.getAttribute("aria-live"), "assertive");
  assert.equal(summary.getAttribute("aria-atomic"), "true");
  assert.equal(summary.getAttribute("tabindex"), "-1");
  assert.equal(summary.focused, true);
  assert.equal(invalid.getAttribute("aria-invalid"), "true");
  assert.equal(invalid.getAttribute("aria-describedby"), "id_display_code_error");
  assert.equal(preserved.value, "Keep this value");

  const link = summary.querySelector("a[href]");
  assert.ok(link);
  assert.equal(link.getAttribute("href"), "#id_display_code");
  assert.equal(link.textContent, "Display code: This field is required.");
  const click = submissionEvent();
  link.emit("click", click);
  assert.equal(click.defaultPrevented, true);
  assert.equal(invalid.focused, true);
  assert.equal(invalid.scrolled, true);
});

test("wide tables become named keyboard regions and receive explicit header scope", () => {
  const root = new FakeElement("main");
  const region = root.appendChild(new FakeElement("div", {className: "table-scroll"}));
  const table = region.appendChild(new FakeElement("table"));
  const caption = table.appendChild(
    new FakeElement("caption", {textContent: "Neutral evidence comparison"}),
  );
  const thead = table.appendChild(new FakeElement("thead"));
  const headerRow = thead.appendChild(new FakeElement("tr"));
  const columnHeader = headerRow.appendChild(new FakeElement("th"));
  const tbody = table.appendChild(new FakeElement("tbody"));
  const bodyRow = tbody.appendChild(new FakeElement("tr"));
  const rowHeader = bodyRow.appendChild(new FakeElement("th"));
  const documentObject = new FakeDocument(root);

  safety.enhanceScrollableTables(documentObject);
  assert.equal(region.getAttribute("tabindex"), "0");
  assert.equal(region.getAttribute("role"), "region");
  assert.ok(caption.id);
  assert.equal(region.getAttribute("aria-labelledby"), caption.id);
  assert.equal(columnHeader.getAttribute("scope"), "col");
  assert.equal(rowHeader.getAttribute("scope"), "row");
});

test("ordinary status updates are polite while errors remain assertive", () => {
  const root = new FakeElement("main");
  const status = root.appendChild(
    new FakeElement("p", {attributes: {role: "status", "aria-live": "assertive"}}),
  );
  const alert = root.appendChild(new FakeElement("div", {attributes: {role: "alert"}}));
  safety.normalizeLiveRegions(new FakeDocument(root));
  assert.equal(status.getAttribute("aria-live"), "polite");
  assert.equal(status.getAttribute("aria-atomic"), "true");
  assert.equal(alert.getAttribute("aria-live"), "assertive");
  assert.equal(alert.getAttribute("aria-atomic"), "true");
});
