// Shell and claim screens: role picker, tabs, actions, AI decisions, uploads, findings, estimate, FNOL chat.
// Plain JavaScript, no build step. All rules and arithmetic that matter run on the server; the estimate
// total shown here is only a preview.
(function () {
  async function postJSON(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : res.statusText);
    return data;
  }

  async function postForm(url, form) {
    const res = await fetch(url, { method: "POST", body: form });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : res.statusText);
    return data;
  }

  function showMsg(text, ok) {
    const el = document.getElementById("action-msg");
    if (el) {
      el.textContent = text;
      el.classList.toggle("error", !ok);
    } else if (!ok) {
      alert(text);
    }
  }

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([k, v]) => {
      if (k === "text") node.textContent = v;
      else if (k === "value") node.value = v;
      else node.setAttribute(k, v);
    });
    (children || []).forEach((c) => node.appendChild(c));
    return node;
  }

  function inr(n) {
    return "\u20b9" + Number(n).toLocaleString("en-IN", { minimumFractionDigits: 0, maximumFractionDigits: 2 });
  }

  function parseData(node, key, fallback) {
    try {
      return JSON.parse(node.dataset[key] || "null") ?? fallback;
    } catch (e) {
      return fallback;
    }
  }

  // Role picker: switch role, then go to the new role's home page.
  const picker = document.getElementById("role-picker");
  if (picker) {
    picker.addEventListener("change", async () => {
      try {
        const data = await postJSON("/api/session/role", { role: picker.value });
        window.location.href = data.home;
      } catch (err) {
        alert("Could not switch role: " + err.message);
      }
    });
  }

  // Remove claims (demo housekeeping, claims operations): confirm, take the claim off every list, reload.
  document.querySelectorAll(".claim-remove").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm("Remove claim " + btn.dataset.label + " from every list?\n\nIt disappears from My tasks, Claims, Jobs and My claims. Its audit trail is kept.")) return;
      btn.disabled = true;
      try {
        await postJSON("/api/claims/" + encodeURIComponent(btn.dataset.id) + "/remove", {});
        window.location.reload();
      } catch (err) {
        btn.disabled = false;
        alert("Could not remove: " + err.message);
      }
    });
  });

  // Customer sign-in: name and mobile find the policy in mock PAS.
  const signinForm = document.getElementById("signin-form");
  if (signinForm) {
    const msg = document.getElementById("signin-msg");
    signinForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = document.getElementById("signin-btn");
      btn.disabled = true;
      msg.textContent = "Looking up your policy...";
      msg.classList.remove("bad");
      try {
        const data = await postJSON("/api/session/customer", {
          first_name: signinForm.elements.first_name.value, last_name: signinForm.elements.last_name.value,
          mobile: signinForm.elements.mobile.value,
        });
        msg.textContent = "";
        signinForm.classList.add("hidden");
        document.getElementById("signin-policy").textContent = data.user.name + ", policy " + data.policy.policy_no +
          ": " + data.policy.vehicle + " " + data.policy.vehicle_no + " (cover to " + data.policy.end_date + ")";
        document.getElementById("signin-found").classList.remove("hidden");
        document.getElementById("signin-go").focus();
      } catch (err) {
        btn.disabled = false;
        msg.textContent = err.message;
        msg.classList.add("bad");
      }
    });
  }

  // Person picker: another demo person in the same role (for example another customer).
  const personPicker = document.getElementById("person-picker");
  if (personPicker) {
    personPicker.addEventListener("change", async () => {
      try {
        const data = await postJSON("/api/session/role", { role: personPicker.dataset.role, user_id: personPicker.value });
        window.location.href = data.home;
      } catch (err) {
        alert("Could not switch person: " + err.message);
      }
    });
  }

  // Switch role (and person) and open a page: role cards, practice claims and the Next step guide.
  document.querySelectorAll(".guide-go").forEach((btn) => {
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        const body = { role: btn.dataset.role };
        if (btn.dataset.user) body.user_id = btn.dataset.user;
        await postJSON("/api/session/role", body);
        window.location.href = btn.dataset.href;
      } catch (err) {
        btn.disabled = false;
        alert("Could not switch role: " + err.message);
      }
    });
  });

  // Next step guide: hide or show, remembered in this browser.
  const guideBox = document.getElementById("guide");
  const guideShow = document.getElementById("guide-show");
  if (guideBox && guideShow) {
    const setHidden = (hidden) => {
      guideBox.classList.toggle("hidden", hidden);
      guideShow.classList.toggle("hidden", !hidden);
      try { localStorage.setItem("guide-hidden", hidden ? "1" : "0"); } catch (e) { /* private mode */ }
    };
    let stored = null;
    try { stored = localStorage.getItem("guide-hidden"); } catch (e) { /* private mode */ }
    if (stored === "1") setHidden(true);
    document.getElementById("guide-hide").addEventListener("click", () => setHidden(true));
    guideShow.addEventListener("click", () => setHidden(false));
  }

  // Workspace tabs.
  function openTab(tab) {
    document.querySelectorAll(".tab").forEach((t) => {
      t.classList.remove("active");
      t.setAttribute("aria-selected", "false");
    });
    document.querySelectorAll(".tab-body").forEach((b) => b.classList.add("hidden"));
    tab.classList.add("active");
    tab.setAttribute("aria-selected", "true");
    document.getElementById(tab.dataset.tab).classList.remove("hidden");
  }
  function openTabByName(name) {
    const tab = Array.from(document.querySelectorAll(".tab")).find((t) => t.dataset.name === name);
    if (tab) openTab(tab);
  }
  document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => openTab(tab)));
  const tabs = document.querySelector(".tabs[data-default-tab]");
  if (tabs) {
    const first = document.querySelector(".tab");
    const asked = new URLSearchParams(window.location.search).get("tab");
    openTabByName(asked || tabs.dataset.defaultTab);
    if (asked && !document.querySelector(".tab.active")) openTabByName(tabs.dataset.defaultTab);
    if (!document.querySelector(".tab.active") && first) openTab(first);
  }
  document.querySelectorAll(".goto-tab").forEach((b) => b.addEventListener("click", () => openTabByName(b.dataset.goto)));

  // Generic action buttons: POST the body (plus a note if the action asks for one), then reload.
  document.querySelectorAll(".action").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const body = parseData(btn, "body", {});
      if (btn.dataset.prompt) {
        const note = prompt(btn.dataset.prompt);
        if (note === null) return;
        body.note = note;
      }
      btn.disabled = true;
      showMsg("Working...", true);
      try {
        await postJSON(btn.dataset.api, body);
        window.location.reload();
      } catch (err) {
        btn.disabled = false;
        showMsg(err.message, false);
      }
    });
  });

  // Accept or override an AI result. An override needs a note; a document check override needs the verdict.
  document.querySelectorAll(".ai-decide").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const body = { decision: btn.dataset.decision };
      if (body.decision === "overridden") {
        const note = prompt("Why are you overriding the AI? (required)");
        if (!note) return;
        body.note = note;
        if (btn.dataset.task === "check_document") {
          const verdict = prompt("Your verdict for this document: pass or fail", "pass");
          if (!verdict || !["pass", "fail"].includes(verdict.trim().toLowerCase())) return;
          body.corrected = { verdict: verdict.trim().toLowerCase() };
        }
      }
      btn.disabled = true;
      try {
        await postJSON("/api/ai-results/" + btn.dataset.result + "/decision", body);
        window.location.reload();
      } catch (err) {
        btn.disabled = false;
        showMsg(err.message, false);
      }
    });
  });

  // Document uploads (customer evidence, garage invoice documents).
  document.querySelectorAll(".upload-form").forEach((form) => {
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = form.querySelector("button");
      btn.disabled = true;
      btn.textContent = "Uploading...";
      try {
        await postForm(form.dataset.api, new FormData(form));
        window.location.reload();
      } catch (err) {
        btn.disabled = false;
        btn.textContent = "Upload";
        showMsg("Upload failed: " + err.message, false);
      }
    });
  });

  function partSelect(catalogue, filter, selected) {
    const sel = el("select", { class: "part" });
    sel.appendChild(el("option", { value: "", text: "Choose a part" }));
    catalogue.filter(filter).forEach((p) => {
      const o = el("option", { value: p.id, text: p.name + " (" + p.material + ", " + inr(p.price) + ")" });
      if (p.id === selected) o.selected = true;
      sel.appendChild(o);
    });
    return sel;
  }

  // Survey: the findings editor (AI suggestion pre-filled; ops can change, add or remove parts).
  const findings = document.getElementById("findings-editor");
  if (findings) {
    const catalogue = parseData(findings, "catalogue", []);
    const table = el("table", { class: "table compact" });
    table.appendChild(el("thead", {}, [el("tr", {}, ["Part", "Action", "Severity", ""].map((h) => el("th", { text: h })))]));
    const tbody = el("tbody");
    table.appendChild(tbody);
    findings.appendChild(table);
    const addRow = (f) => {
      f = f || {};
      const action = el("select", { class: "act" }, ["repair", "replace"].map((a) => el("option", { value: a, text: a })));
      action.value = f.action || "replace";
      const sev = el("select", { class: "sev" }, ["minor", "moderate", "severe"].map((a) => el("option", { value: a, text: a })));
      sev.value = f.severity || "moderate";
      const del = el("button", { class: "btn btn-sm btn-ghost", type: "button", text: "Remove" });
      const hint = f.ai_part ? el("div", { class: "muted small", text: "AI: " + f.ai_part + (f.location ? ", " + f.location : "") }) : el("span");
      const tr = el("tr", {}, [el("td", {}, [partSelect(catalogue, (p) => p.material !== "paint_material", f.part_id), hint]),
        el("td", {}, [action]), el("td", {}, [sev]), el("td", {}, [del])]);
      del.addEventListener("click", () => tr.remove());
      tbody.appendChild(tr);
    };
    parseData(findings, "suggested", []).forEach(addRow);
    document.getElementById("findings-add").addEventListener("click", () => addRow());
    document.getElementById("findings-save").addEventListener("click", async (e) => {
      const rows = Array.from(tbody.querySelectorAll("tr")).map((tr) => ({
        part_id: tr.querySelector(".part").value, action: tr.querySelector(".act").value, severity: tr.querySelector(".sev").value,
      }));
      if (rows.some((r) => !r.part_id)) return showMsg("Choose a catalogue part on every row", false);
      e.target.disabled = true;
      try {
        await postJSON(findings.dataset.api, { findings: rows });
        window.location.reload();
      } catch (err) {
        e.target.disabled = false;
        showMsg(err.message, false);
      }
    });
  }

  // Garage: the estimate builder. Prices come from the catalogue; the server re-prices every line.
  const builder = document.getElementById("estimate-builder");
  if (builder) {
    const catalogue = parseData(builder, "catalogue", []);
    const byId = Object.fromEntries(catalogue.map((p) => [p.id, p]));
    const rate = Number(builder.dataset.labourRate || 0);
    const gst = Number(builder.dataset.gstRate || 0); // GST rate from rules.yaml; the server recomputes
    const table = el("table", { class: "table compact" });
    table.appendChild(el("thead", {}, [el("tr", {}, ["Type", "Item", "Qty / hours", "Amount", ""].map((h) => el("th", { text: h })))]));
    const tbody = el("tbody");
    table.appendChild(tbody);
    builder.appendChild(table);
    const total = document.getElementById("estimate-total");

    const lineAmount = (tr) => {
      const qty = Number(tr.querySelector(".qty").value || 0);
      if (tr.dataset.kind === "labour") return qty * rate;
      const p = byId[tr.querySelector(".part").value];
      return p ? p.price * qty : 0;
    };
    const refresh = () => {
      let sum = 0;
      tbody.querySelectorAll("tr").forEach((tr) => {
        const a = lineAmount(tr);
        tr.querySelector(".amt").textContent = inr(a);
        sum += a;
      });
      total.textContent = "Total " + inr(sum) + " + GST " + Math.round(gst * 100) + "% " + inr(Math.round(sum * gst)) + " = " + inr(Math.round(sum * (1 + gst)));
    };
    const addLine = (kind, line) => {
      line = line || {};
      let item;
      if (kind === "labour") item = el("input", { class: "desc", type: "text", placeholder: "Labour description", value: line.description || "" });
      else item = partSelect(catalogue, (p) => (kind === "paint_material") === (p.material === "paint_material"), line.part_id);
      const qty = el("input", { class: "qty", type: "number", min: "0.5", step: "0.5", value: line.qty || 1 });
      const del = el("button", { class: "btn btn-sm btn-ghost", type: "button", text: "Remove" });
      const tr = el("tr", {}, [el("td", { text: kind.replace("_", " ") + (kind === "labour" ? " @ " + inr(rate) + "/h" : "") }),
        el("td", {}, [item]), el("td", {}, [qty]), el("td", { class: "amt num" }), el("td", {}, [del])]);
      tr.dataset.kind = kind;
      del.addEventListener("click", () => { tr.remove(); refresh(); });
      tr.addEventListener("input", refresh);
      tr.addEventListener("change", refresh);
      tbody.appendChild(tr);
      refresh();
    };
    parseData(builder, "existing", []).forEach((l) => addLine(l.kind, l));
    const practice = document.getElementById("estimate-practice");
    if (practice) {
      practice.addEventListener("click", () => {
        tbody.innerHTML = "";
        parseData(practice, "lines", []).forEach((l) => addLine(l.kind, l.kind === "labour" ? { ...l, qty: l.hours } : l));
      });
    }
    document.querySelectorAll("[data-add]").forEach((b) => b.addEventListener("click", () => addLine(b.dataset.add)));
    refresh();
    document.getElementById("estimate-save").addEventListener("click", async (e) => {
      const lines = Array.from(tbody.querySelectorAll("tr")).map((tr) => {
        const qty = Number(tr.querySelector(".qty").value || 0);
        if (tr.dataset.kind === "labour") return { kind: "labour", description: tr.querySelector(".desc").value, hours: qty };
        return { kind: tr.dataset.kind, part_id: tr.querySelector(".part").value, qty };
      });
      if (!lines.length) return showMsg("Add at least one line", false);
      e.target.disabled = true;
      try {
        await postJSON(builder.dataset.api, { lines });
        window.location.reload();
      } catch (err) {
        e.target.disabled = false;
        showMsg(err.message, false);
      }
    });
  }

  // Customer: report a claim by chat.
  const report = document.getElementById("report");
  if (report) {
    const log = document.getElementById("chat-log");
    const chatForm = document.getElementById("chat-form");
    const text = document.getElementById("chat-text");
    const fileInput = document.getElementById("chat-file");
    const attached = document.getElementById("chat-attached");
    const confirmForm = document.getElementById("confirm-form");
    const confirmBtn = document.getElementById("confirm-btn");
    const confirmMsg = document.getElementById("confirm-msg");
    const state = { turns: [], resultIds: [], fnolId: null, pending: [], complete: false, docs: {} };
    const docBoxes = Array.from(document.querySelectorAll(".fnol-doc"));
    const docsReady = () => docBoxes.every((box) => (state.docs[box.dataset.doc] || []).length > 0);
    const updateConfirm = () => {
      confirmBtn.disabled = !(state.complete && docsReady());
      if (!state.complete) confirmMsg.textContent = "The assistant still needs a few details.";
      else if (!docsReady()) confirmMsg.textContent = "Upload the documents to report the claim.";
      else confirmMsg.textContent = "Check the details, then confirm.";
    };
    const showDocs = (docs) => {
      state.docs = docs || {};
      docBoxes.forEach((box) => {
        const files = state.docs[box.dataset.doc] || [];
        const out = box.querySelector(".fnol-doc-files");
        out.textContent = files.length ? files.join(", ") : "Not uploaded";
        box.classList.toggle("done", files.length > 0);
      });
      updateConfirm();
    };
    document.querySelectorAll(".fnol-doc-input").forEach((input) => {
      input.addEventListener("change", async () => {
        const box = input.closest(".fnol-doc");
        for (const f of input.files) {
          const fd = new FormData();
          fd.append("file", f);
          fd.append("doc_type", input.dataset.doc);
          if (state.fnolId) fd.append("fnol_id", state.fnolId);
          box.querySelector(".fnol-doc-files").textContent = "Uploading " + f.name + "...";
          try {
            const up = await postForm("/api/fnol/documents", fd);
            state.fnolId = up.fnol_id;
            showDocs(up.documents);
          } catch (err) {
            box.querySelector(".fnol-doc-files").textContent = "Could not upload " + f.name + ": " + err.message;
          }
        }
        input.value = "";
      });
    });
    // Practice claim: put the example's next customer message in the box (first message, then the follow-up).
    const practiceFill = document.getElementById("practice-fill");
    if (practiceFill) {
      practiceFill.addEventListener("click", () => {
        const said = state.turns.filter((t) => t.speaker === "customer").length;
        text.value = said === 0 ? practiceFill.dataset.message : practiceFill.dataset.follow;
        text.focus();
      });
    }

    const say = (who, words) => {
      log.appendChild(el("div", { class: "msg msg-" + who, text: words }));
      log.scrollTop = log.scrollHeight;
    };
    state.turns.push({ speaker: "assistant", text: log.querySelector(".msg").textContent });

    fileInput.addEventListener("change", async () => {
      for (const f of fileInput.files) {
        const fd = new FormData();
        fd.append("file", f);
        if (state.fnolId) fd.append("fnol_id", state.fnolId);
        try {
          const up = await postForm("/api/fnol/upload", fd);
          state.fnolId = up.fnol_id;
          state.pending.push(up.file);
          const photos = state.docs.damage_photos || [];
          showDocs({ ...state.docs, damage_photos: photos.concat([up.name]) });
          say("customer", "[attached " + up.name + "]");
        } catch (err) {
          say("assistant", "Could not attach " + f.name + ": " + err.message);
        }
      }
      fileInput.value = "";
      attached.textContent = state.pending.length ? state.pending.length + " file(s) will go with your next message." : "";
    });

    const fill = (fields) => {
      Object.entries(fields || {}).forEach(([k, v]) => {
        const input = confirmForm.elements[k];
        if (!input || input.readOnly || v === null || v === undefined) return;
        if (input.type === "checkbox") input.checked = !!v;
        else input.value = v;
      });
    };

    chatForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const words = text.value.trim();
      if (!words) return;
      say("customer", words);
      state.turns.push({ speaker: "customer", text: words });
      text.value = "";
      const sendBtn = document.getElementById("chat-send");
      sendBtn.disabled = true;
      try {
        const data = await postJSON("/api/fnol/chat", { turns: state.turns, fnol_id: state.fnolId, files: state.pending });
        state.fnolId = data.fnol_id;
        state.pending = [];
        attached.textContent = "";
        const out = data.result.output;
        state.resultIds.push(data.result.id);
        state.turns.push({ speaker: "assistant", text: out.reply });
        say("assistant", out.reply);
        fill(out.extracted);
        document.getElementById("suggested-type").textContent =
          "Suggested claim type: " + out.suggested_claim_type.toUpperCase() + (out.missing_fields.length ? ". Still needed: " + out.missing_fields.join(", ") : "");
        state.complete = !!out.complete;
        updateConfirm();
      } catch (err) {
        say("assistant", "Sorry, something went wrong: " + err.message);
      } finally {
        sendBtn.disabled = false;
      }
    });

    confirmForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fields = {};
      Array.from(confirmForm.elements).forEach((input) => {
        if (!input.name || input.name === "garage_id") return;
        fields[input.name] = input.type === "checkbox" ? input.checked : input.value;
      });
      confirmBtn.disabled = true;
      confirmMsg.textContent = "Reporting your claim...";
      try {
        const data = await postJSON("/api/fnol/confirm", {
          fnol_id: state.fnolId, ai_result_ids: state.resultIds, fields, garage_id: confirmForm.elements.garage_id.value,
        });
        window.location.href = "/tracker?claim=" + encodeURIComponent(data.id);
      } catch (err) {
        confirmBtn.disabled = false;
        confirmMsg.textContent = err.message;
      }
    });
  }

  // Mock console: force the next bank outcome.
  const save = document.getElementById("bank-outcome-save");
  if (save) {
    save.addEventListener("click", async () => {
      const msg = document.getElementById("bank-outcome-msg");
      const outcome = document.getElementById("bank-outcome").value;
      try {
        await postJSON("/api/mock/bank/next-outcome", { outcome });
        msg.textContent = "Next payment will be: " + outcome + ".";
      } catch (err) {
        msg.textContent = "Could not set outcome: " + err.message;
      }
    });
  }
})();
