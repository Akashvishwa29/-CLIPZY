"use strict";

const editingPanels = new Map();
const reusedEditingControls = {
  create: {
    fields: ["caption_language", "caption_style", "meme_intensity"],
    effects: ["enable_captions", "enable_memes", "enable_zooms", "enable_sound_effects"],
    standardOnly: ["editing_style", "meme_format"],
    defaultValues: { meme_intensity: "low" },
  },
  compare: {
    fields: ["cmp-caption-lang", "cmp-caption-style", "cmp-meme-intensity"],
    effects: ["cmp-en-captions", "cmp-en-memes", "cmp-en-zooms", "cmp-en-sfx", "cmp-en-effects"],
    standardOnly: [],
    defaultValues: { "cmp-meme-intensity": "low", "cmp-en-zooms": false },
  },
};

for (const panel of document.querySelectorAll("[data-editing]")) {
  const workflow = panel.dataset.editing;
  const mapping = reusedEditingControls[workflow];
  const toggle = panel.querySelector("[data-edit-toggle]");
  const settings = panel.querySelector("[data-edit-settings]");
  const standard = panel.querySelector("[data-edit-standard]");
  const processingMode = panel.querySelector("[data-processing-mode]");
  const cloudNote = panel.querySelector("[data-cloud-note]");
  const transfers = [
    ...mapping.fields.map(id => [id, ".adv-field", "[data-edit-fields]"]),
    ...mapping.effects.map(id => [id, "label", "[data-edit-effects]"]),
  ].map(([id, wrapper, destination]) => {
    const control = document.getElementById(id);
    const element = control.closest(wrapper);
    const marker = document.createComment(id);
    element.before(marker);
    const property = control.type === "checkbox" ? "checked" : "value";
    const defaultValue = mapping.defaultValues[id];
    return {
      control, element, marker, property,
      destination: panel.querySelector(destination),
      standardValue: control[property],
      advancedValue: defaultValue,
    };
  });

  // The same form controls move between panels. Standard and advanced values are kept independently.
  let wasEnabled = false;
  const refresh = () => {
    const enabled = toggle.getAttribute("aria-checked") === "true";
    if (enabled !== wasEnabled) {
      for (const entry of transfers) {
        const { control, element, marker, property, destination } = entry;
        if (enabled) {
          entry.standardValue = control[property];
          control[property] = entry.advancedValue ?? entry.standardValue;
          destination.append(element);
        } else {
          entry.advancedValue = control[property];
          control[property] = entry.standardValue;
          marker.after(element);
        }
      }
      for (const id of mapping.standardOnly) {
        document.getElementById(id).closest(".adv-field").hidden = enabled;
      }
      wasEnabled = enabled;
    }
    settings.hidden = !enabled;
    standard.hidden = enabled;
    toggle.textContent = enabled ? "On" : "Off";
  };

  processingMode.addEventListener("change", () => {
    cloudNote.hidden = processingMode.value === "local";
  });
  toggle.addEventListener("click", () => {
    toggle.setAttribute("aria-checked", String(toggle.getAttribute("aria-checked") !== "true"));
    refresh();
  });
  refresh();
  editingPanels.set(workflow, { toggle, settings, processingMode, mapping });
}

fetch("/api/editing/presets")
  .then(response => {
    if (!response.ok) throw new Error("Preset request failed");
    return response.json();
  })
  .then(({ presets }) => {
    for (const { settings } of editingPanels.values()) {
      const select = settings.querySelector('[data-setting="preset"]');
      const selected = select.value;
      select.replaceChildren(...Object.entries(presets).map(([id, preset]) => new Option(preset.label, id)));
      select.value = selected;
    }
  })
  .catch(() => {
    // The built-in Smart Auto option remains usable if the catalog is unavailable.
  });

function appendEditingSettings(form, workflow) {
  const { toggle, settings, processingMode, mapping } = editingPanels.get(workflow);
  const enabled = toggle.getAttribute("aria-checked") === "true";
  form.set("advanced_editing_enabled", String(enabled));
  if (!enabled) return;
  const advanced = {};
  for (const field of settings.querySelectorAll("[data-setting]")) {
    advanced[field.dataset.setting] = field.type === "checkbox" ? field.checked : field.value;
  }
  advanced.smart_zooms = document.getElementById(mapping.effects[2]).checked;
  advanced.meme_intensity = document.getElementById(mapping.fields[2]).value;
  form.set("advanced_settings", JSON.stringify(advanced));
  form.set("processing_mode", processingMode.value);
}
