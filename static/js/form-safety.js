"use strict";

(function exposeFormSafety(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root && root.document) {
    root.Care4FormSafety = api;
    api.install(root.document, root);
  }
})(typeof window === "undefined" ? globalThis : window, () => {
  const SUBMIT_CONTROLS = "button[type='submit'], input[type='submit']";
  const FIELD_CONTROLS = "input[id], select[id], textarea[id]";

  function tokens(value) {
    return String(value || "")
      .trim()
      .split(/\s+/u)
      .filter(Boolean);
  }

  function addToken(element, attribute, value) {
    const values = tokens(element.getAttribute(attribute));
    if (!values.includes(value)) values.push(value);
    element.setAttribute(attribute, values.join(" "));
  }

  function mutatesServerState(form) {
    const method = String(form.getAttribute("method") || "get").toLowerCase();
    return method !== "get" && method !== "dialog";
  }

  function announce(form, message) {
    const documentObject = form.ownerDocument;
    const status = documentObject && documentObject.getElementById("care4-ui-status");
    if (status) status.textContent = message;
  }

  function unlockForm(form) {
    delete form.dataset.submitting;
    form.removeAttribute("aria-busy");
    form.querySelectorAll(SUBMIT_CONTROLS).forEach((control) => {
      if (control.getAttribute("data-submit-lock-owned") !== "true") return;
      control.disabled = false;
      control.removeAttribute("aria-disabled");
      control.removeAttribute("data-submit-lock-owned");
    });
    announce(form, "");
  }

  function lockForm(form) {
    form.dataset.submitting = "true";
    form.setAttribute("aria-busy", "true");
    form.querySelectorAll(SUBMIT_CONTROLS).forEach((control) => {
      if (control.disabled) return;
      control.setAttribute("data-submit-lock-owned", "true");
      control.disabled = true;
      control.setAttribute("aria-disabled", "true");
    });
  }

  function bindSubmissionLock(form, browserWindow) {
    if (!mutatesServerState(form) || form.dataset.submitSafetyBound === "true") return;
    form.dataset.submitSafetyBound = "true";
    form.addEventListener("submit", (event) => {
      if (form.dataset.submitting === "true") {
        event.preventDefault();
        announce(form, "This form is already submitting. Please wait.");
        return;
      }
      form.dataset.submitting = "true";
      form.setAttribute("aria-busy", "true");
      announce(form, "Submitting. Please wait.");

      // Delaying control disabling keeps the activated button's name/value in the
      // browser's submission while still rejecting another submit synchronously.
      browserWindow.setTimeout(() => {
        if (event.defaultPrevented) {
          unlockForm(form);
          return;
        }
        lockForm(form);
      }, 0);
    });
  }

  function controlForError(form, errorList, documentObject) {
    if (errorList.id && errorList.id.endsWith("_error")) {
      const direct = documentObject.getElementById(errorList.id.slice(0, -6));
      if (direct && form.contains(direct)) return direct;
    }
    const controls = form.querySelectorAll(FIELD_CONTROLS);
    for (const control of controls) {
      if (errorList.id && tokens(control.getAttribute("aria-describedby")).includes(errorList.id)) {
        return control;
      }
    }
    if (errorList.parentElement) {
      const nearby = errorList.parentElement.querySelector(FIELD_CONTROLS);
      if (nearby && form.contains(nearby)) return nearby;
    }
    return null;
  }

  function labelForControl(form, control) {
    for (const label of form.querySelectorAll("label[for]")) {
      if (label.getAttribute("for") === control.id) {
        const value = String(label.textContent || "").replace(/\s+/gu, " ").trim();
        if (value) return value.replace(/:\s*$/u, "");
      }
    }
    return control.getAttribute("aria-label") || control.name || "Field";
  }

  function errorMessage(errorList) {
    const messages = Array.from(errorList.querySelectorAll("li"))
      .map((item) => String(item.textContent || "").replace(/\s+/gu, " ").trim())
      .filter(Boolean);
    return messages.join(" ") || "Review this field.";
  }

  function precedingErrorSummary(form) {
    let sibling = form.previousElementSibling;
    while (sibling) {
      if (sibling.matches && sibling.matches(".error-summary")) return sibling;
      if (sibling.matches && sibling.matches("form")) break;
      sibling = sibling.previousElementSibling;
    }
    return null;
  }

  function uniqueId(documentObject, prefix) {
    let counter = 1;
    while (documentObject.getElementById(`${prefix}-${counter}`)) counter += 1;
    return `${prefix}-${counter}`;
  }

  function normalizeErrorSummary(summary, documentObject, focusable = false) {
    summary.classList.add("error-summary");
    summary.setAttribute("role", "alert");
    summary.setAttribute("aria-live", "assertive");
    summary.setAttribute("aria-atomic", "true");
    if (!summary.id) summary.id = uniqueId(documentObject, "care4-error-summary");
    if (focusable) {
      summary.setAttribute("tabindex", "-1");
      summary.setAttribute("data-error-summary", "true");
    }
  }

  function createErrorSummary(form, documentObject) {
    const summary = documentObject.createElement("div");
    const heading = documentObject.createElement("h2");
    const guidance = documentObject.createElement("p");
    heading.textContent = "There is a problem";
    guidance.textContent = "Review the linked fields below. Your other entries are preserved.";
    summary.appendChild(heading);
    summary.appendChild(guidance);
    form.insertBefore(summary, form.firstChild);
    return summary;
  }

  function existingSummaryTargets(summary) {
    return new Set(
      Array.from(summary.querySelectorAll("a[href]"))
        .map((link) => String(link.getAttribute("href") || ""))
        .filter((href) => href.startsWith("#"))
        .map((href) => href.slice(1)),
    );
  }

  function appendErrorLinks(summary, entries, documentObject) {
    const existingTargets = existingSummaryTargets(summary);
    const missing = entries.filter((entry) => !existingTargets.has(entry.control.id));
    if (!missing.length) return;
    const list = documentObject.createElement("ul");
    list.className = "error-summary-links";
    list.setAttribute("data-error-summary-links", "true");
    for (const entry of missing) {
      const item = documentObject.createElement("li");
      const link = documentObject.createElement("a");
      link.setAttribute("href", `#${entry.control.id}`);
      link.textContent = `${entry.label}: ${entry.message}`;
      link.addEventListener("click", (event) => {
        event.preventDefault();
        entry.control.focus();
        if (typeof entry.control.scrollIntoView === "function") {
          entry.control.scrollIntoView({block: "center", inline: "nearest"});
        }
      });
      item.appendChild(link);
      list.appendChild(item);
    }
    summary.appendChild(list);
  }

  function enhanceFormErrors(form, documentObject) {
    const entries = [];
    const seen = new Set();
    for (const errorList of form.querySelectorAll(".errorlist")) {
      if (errorList.classList.contains("nonfield")) continue;
      const control = controlForError(form, errorList, documentObject);
      if (!control || !control.id || seen.has(control.id)) continue;
      seen.add(control.id);
      control.setAttribute("aria-invalid", "true");
      if (!errorList.id) errorList.id = `${control.id}-error`;
      addToken(control, "aria-describedby", errorList.id);
      entries.push({
        control,
        label: labelForControl(form, control),
        message: errorMessage(errorList),
      });
    }

    let summary = precedingErrorSummary(form);
    if (
      summary &&
      !entries.length &&
      !summary.hasAttribute("data-error-summary") &&
      !summary.querySelector(".errorlist")
    ) {
      summary = null;
    }
    if (!summary && entries.length) summary = createErrorSummary(form, documentObject);
    if (!summary) return null;
    normalizeErrorSummary(summary, documentObject, true);
    appendErrorLinks(summary, entries, documentObject);
    return summary;
  }

  function enhanceErrorSummaries(documentObject) {
    for (const form of documentObject.querySelectorAll("form")) {
      enhanceFormErrors(form, documentObject);
    }
    for (const summary of documentObject.querySelectorAll(".error-summary")) {
      normalizeErrorSummary(summary, documentObject);
    }
    const first = documentObject.querySelector("[data-error-summary]");
    if (first && typeof first.focus === "function") first.focus();
  }

  function accessibleTableName(region, table, documentObject) {
    const caption = table.querySelector("caption");
    if (caption && String(caption.textContent || "").trim()) {
      if (!caption.id) caption.id = uniqueId(documentObject, "care4-table-caption");
      region.setAttribute("aria-labelledby", caption.id);
      return;
    }
    let sibling = region.previousElementSibling;
    while (sibling) {
      if (sibling.matches && sibling.matches("h1, h2, h3, h4, h5, h6")) {
        if (!sibling.id) sibling.id = uniqueId(documentObject, "care4-table-heading");
        region.setAttribute("aria-labelledby", sibling.id);
        return;
      }
      sibling = sibling.previousElementSibling;
    }
    region.setAttribute("aria-label", "Scrollable data table");
  }

  function enhanceScrollableTables(documentObject) {
    for (const region of documentObject.querySelectorAll(".table-scroll")) {
      const table = region.querySelector("table");
      if (!table) continue;
      if (!region.hasAttribute("tabindex")) region.setAttribute("tabindex", "0");
      if (!region.hasAttribute("role")) region.setAttribute("role", "region");
      if (!region.hasAttribute("aria-label") && !region.hasAttribute("aria-labelledby")) {
        accessibleTableName(region, table, documentObject);
      }
      region.setAttribute("data-scroll-region", "true");
      for (const heading of table.querySelectorAll("thead th")) {
        if (!heading.hasAttribute("scope")) heading.setAttribute("scope", "col");
      }
      for (const heading of table.querySelectorAll("tbody th")) {
        if (!heading.hasAttribute("scope")) heading.setAttribute("scope", "row");
      }
    }
  }

  function normalizeLiveRegions(documentObject) {
    for (const status of documentObject.querySelectorAll("[role='status']")) {
      status.setAttribute("aria-live", "polite");
      status.setAttribute("aria-atomic", "true");
    }
    for (const alert of documentObject.querySelectorAll("[role='alert']")) {
      alert.setAttribute("aria-live", "assertive");
      alert.setAttribute("aria-atomic", "true");
    }
  }

  function initialize(documentObject, browserWindow) {
    enhanceErrorSummaries(documentObject);
    enhanceScrollableTables(documentObject);
    normalizeLiveRegions(documentObject);
    const forms = Array.from(documentObject.querySelectorAll("form")).filter(mutatesServerState);
    forms.forEach((form) => bindSubmissionLock(form, browserWindow));
    return forms;
  }

  function install(documentObject, browserWindow) {
    documentObject.addEventListener("DOMContentLoaded", () => {
      initialize(documentObject, browserWindow);
    });
    browserWindow.addEventListener("pageshow", () => {
      documentObject.querySelectorAll("form").forEach(unlockForm);
    });
  }

  return Object.freeze({
    bindSubmissionLock,
    enhanceErrorSummaries,
    enhanceFormErrors,
    enhanceScrollableTables,
    initialize,
    install,
    lockForm,
    mutatesServerState,
    normalizeLiveRegions,
    unlockForm,
  });
});
