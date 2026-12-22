(() => {
  const S = () => window.OfferStudio || {};
  const esc = (v) => (S().escapeHtml ? S().escapeHtml(v) : String(v || ""));

  let categories = [];
  let topicPresets = [];
  let newsletters = [];
  let pollsList = [];
  let defaultPollFields = [];
  let activeCategory = "formal";
  let annMode = "simple"; // "simple" | "bulk"
  let nlMode = "simple";  // "simple" | "bulk"
  let annRows = [{ name: "", email: "", university: "" }];
  let nlRows = [{ name: "", email: "" }];

  let pollBuilderFields = [];
  let formBuilderFields = [];
  let savedEmailTemplates = [];
  let selectedRespToken = "__all__";
  let lastCombinedExportRows = [];

  const isEmail = (v) => /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test((v || "").trim());

  function collectSmtp() {
    return S().collectSmtpForm ? S().collectSmtpForm(false) : {};
  }

  function setAnnSubtab(key) {
    document.querySelectorAll("[data-ann-subtab]").forEach((b) => {
      b.classList.toggle("active", b.dataset.annSubtab === key);
    });
    document.querySelectorAll("[data-ann-subpanel]").forEach((p) => {
      p.hidden = p.dataset.annSubpanel !== key;
    });
    if (key === "responses") {
      loadPollResponses();
    }
  }

  // -------------------------------------------------------------------------
  // 2-col (Newsletter) & 3-col (Announcement + University) Recipient Grid
  // -------------------------------------------------------------------------
  function renderRecipientTable(tbodyId, statsId, rowsRef, withUniversity = false) {
    const tbody = document.getElementById(tbodyId);
    const stats = document.getElementById(statsId);
    if (!tbody) return;
    if (!rowsRef.length) {
      rowsRef.push(withUniversity ? { name: "", email: "", university: "" } : { name: "", email: "" });
    }

    tbody.innerHTML = "";
    rowsRef.forEach((row, idx) => {
      const tr = document.createElement("tr");
      tr.innerHTML = withUniversity
        ? `
          <td><input type="text" class="js-r-name" value="${esc(row.name || "")}" placeholder="Name *" /></td>
          <td><input type="email" class="js-r-email" value="${esc(row.email || "")}" placeholder="Email ID *" /></td>
          <td><input type="text" class="js-r-univ" value="${esc(row.university || "")}" placeholder="University Name" /></td>
          <td style="text-align:center;"><button type="button" class="btn btn-ghost btn-sm js-r-del" title="Remove">✕</button></td>
        `
        : `
          <td><input type="text" class="js-r-name" value="${esc(row.name || "")}" placeholder="Name *" /></td>
          <td><input type="email" class="js-r-email" value="${esc(row.email || "")}" placeholder="Email ID *" /></td>
          <td style="text-align:center;"><button type="button" class="btn btn-ghost btn-sm js-r-del" title="Remove">✕</button></td>
        `;
      const nameInp = tr.querySelector(".js-r-name");
      const emailInp = tr.querySelector(".js-r-email");
      const univInp = tr.querySelector(".js-r-univ");
      const syncRow = () => {
        row.name = nameInp.value;
        row.email = emailInp.value;
        if (univInp) row.university = univInp.value;
        updateStats();
      };
      nameInp.addEventListener("input", syncRow);
      emailInp.addEventListener("input", syncRow);
      univInp?.addEventListener("input", syncRow);
      tr.querySelector(".js-r-del").addEventListener("click", () => {
        rowsRef.splice(idx, 1);
        renderRecipientTable(tbodyId, statsId, rowsRef, withUniversity);
      });
      tbody.appendChild(tr);
    });

    function updateStats() {
      if (!stats) return;
      let v = 0, d = 0, inv = 0;
      const s = new Set();
      rowsRef.forEach((r) => {
        const rn = (r.name || "").trim();
        const re = (r.email || "").trim().toLowerCase();
        if (!rn && !re) return;
        if (!rn || !isEmail(re)) inv += 1;
        else if (s.has(re)) d += 1;
        else { s.add(re); v += 1; }
      });
      stats.textContent = `${v} valid recipients` + (d ? ` · ${d} duplicates ignored` : "") + (inv ? ` · ${inv} incomplete/invalid` : "");
    }
    updateStats();
  }

  function cleanValidRecipients(rowsRef) {
    const out = [];
    const seen = new Set();
    rowsRef.forEach((r) => {
      const name = (r.name || "").replace(/\s+/g, " ").trim();
      const email = (r.email || "").trim().toLowerCase();
      const university = (r.university || "").replace(/\s+/g, " ").trim();
      if (!name || !isEmail(email) || seen.has(email)) return;
      seen.add(email);
      out.push({ name, email, university });
    });
    return out;
  }

  async function importRecipientText(rawText, rowsRef, tbodyId, statsId, withUniversity = false) {
    if (!(rawText || "").trim()) return;
    const res = await fetch("/api/announcements/parse-recipients", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: rawText }),
    });
    const data = await res.json();
    if (!res.ok) {
      S().showToast(data.error || "Could not parse pasted rows");
      return;
    }
    const existing = rowsRef.filter((r) => (r.name || "").trim() || (r.email || "").trim());
    const incoming = (data.rows || []).map((r) =>
      withUniversity ? { name: r.name, email: r.email, university: r.university || "" } : { name: r.name, email: r.email }
    );
    const merged = [...existing, ...incoming];
    rowsRef.splice(0, rowsRef.length, ...(merged.length ? merged : [withUniversity ? { name: "", email: "", university: "" } : { name: "", email: "" }]));
    renderRecipientTable(tbodyId, statsId, rowsRef, withUniversity);
    S().showToast(`Added ${incoming.length} recipients`);
  }

  async function importRecipientFile(file, rowsRef, tbodyId, statsId, withUniversity = false) {
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch("/api/announcements/parse-recipients", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) {
      S().showToast(data.error || "Failed to parse file");
      return;
    }
    const existing = rowsRef.filter((r) => (r.name || "").trim() || (r.email || "").trim());
    const incoming = (data.rows || []).map((r) =>
      withUniversity ? { name: r.name, email: r.email, university: r.university || "" } : { name: r.name, email: r.email }
    );
    const merged = [...existing, ...incoming];
    rowsRef.splice(0, rowsRef.length, ...(merged.length ? merged : [withUniversity ? { name: "", email: "", university: "" } : { name: "", email: "" }]));
    renderRecipientTable(tbodyId, statsId, rowsRef, withUniversity);
    const skipped = (data.duplicates_skipped || 0) + (data.invalid_rows || []).length;
    S().showToast(`Loaded ${incoming.length} valid rows` + (skipped ? ` (${skipped} skipped)` : ""));
  }

  // -------------------------------------------------------------------------
  // Categories (Formal / Test) + Topic Copy Presets + Preview + Markdown
  // -------------------------------------------------------------------------
  function applyCategoryPreset(catKey, forceFill = false) {
    activeCategory = catKey === "test" ? "test" : "formal";
    document.querySelectorAll("[data-ann-cat]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.annCat === activeCategory);
    });
    const cat = categories.find((c) => c.key === activeCategory) || {
      badge: activeCategory === "test" ? "TEST ANNOUNCEMENT" : "FORMAL ANNOUNCEMENT",
      default_subject: "",
      default_body: "",
    };
    const badgeEl = document.getElementById("annCatBadgeReadout");
    if (badgeEl) badgeEl.textContent = cat.badge;

    const subjEl = document.getElementById("annSubjectInput");
    const bodyEl = document.getElementById("annBodyInput");
    if (forceFill || !(subjEl?.value || "").trim()) subjEl.value = cat.default_subject || "";
    if (forceFill || !(bodyEl?.value || "").trim()) bodyEl.value = cat.default_body || "";
    refreshAnnouncementPreview();
  }

  async function refreshAnnouncementPreview() {
    const frame = document.getElementById("annPreviewFrame");
    if (!frame) return;
    const res = await fetch("/api/announcements/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode: "announcement",
        category: activeCategory,
        sample_name: (document.getElementById("annSimpleName")?.value || "").trim() || "Aarav Sharma",
        sample_university: (document.getElementById("annSimpleUniversity")?.value || "").trim() || "ITM SLS Baroda University",
        greeting_tpl: document.getElementById("annGreetingInput")?.value || "",
        subject: document.getElementById("annSubjectInput")?.value || "",
        body: document.getElementById("annBodyInput")?.value || "",
        action_label: document.getElementById("annActionLabel")?.value || "",
        action_url: document.getElementById("annActionUrl")?.value || "",
        include_logo: Boolean(document.getElementById("annIncludeLogoCheck")?.checked),
      }),
    });
    if (!res.ok) return;
    const data = await res.json();
    frame.srcdoc = data.html_body || "";
  }

  async function refreshNewsletterPreview() {
    const frame = document.getElementById("nlPreviewFrame");
    if (!frame || frame.hidden) return;
    const res = await fetch("/api/announcements/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode: "newsletter",
        category: "newsletter",
        sample_name: (document.getElementById("nlSimpleName")?.value || "").trim() || "Diya Patel",
        subject: document.getElementById("nlSubjectInput")?.value || "",
        body: document.getElementById("nlBodyInput")?.value || "",
        newsletter_slug: document.getElementById("nlAssetSelect")?.value || "",
        attach_file: Boolean(document.getElementById("nlAttachFileCheck")?.checked),
      }),
    });
    if (!res.ok) return;
    const data = await res.json();
    frame.srcdoc = data.html_body || "";
  }

  function applyMarkdownToTextarea(textareaId, cmd) {
    const ta = document.getElementById(textareaId);
    if (!ta) return;
    const start = ta.selectionStart || 0;
    const end = ta.selectionEnd || 0;
    const selected = ta.value.slice(start, end) || (cmd === "list" ? "Item 1" : "text");
    let inserted = selected;
    if (cmd === "bold") inserted = `**${selected}**`;
    else if (cmd === "italic") inserted = `*${selected}*`;
    else if (cmd === "list") {
      inserted = selected.split("\n").map((l) => (l.trim().startsWith("- ") ? l : `- ${l}`)).join("\n");
    } else if (cmd === "link") {
      const url = window.prompt("Enter Link URL (https://...):", "https://");
      if (!url) return;
      const lbl = selected === "text" ? "Open Link" : selected;
      inserted = `[${lbl}](${url.trim()})`;
    }
    ta.setRangeText(inserted, start, end, "end");
    ta.focus();
    ta.dispatchEvent(new Event("input", { bubbles: true }));
  }

  // -------------------------------------------------------------------------
  // Newsletter 20+ MB Chunked / Signed Upload
  // -------------------------------------------------------------------------
  function populateNewsletterSelect(selectSlug = "") {
    const sel = document.getElementById("nlAssetSelect");
    const meta = document.getElementById("nlAssetMeta");
    if (!sel) return;
    const current = selectSlug || sel.value;
    sel.innerHTML = '<option value="">-- Select Uploaded Newsletter File --</option>' +
      newsletters.map((n) => `<option value="${esc(n.slug)}">${esc(n.original_name)} (${esc(n.size_label || "")})</option>`).join("");
    if (current && newsletters.some((n) => n.slug === current)) sel.value = current;
    else if (!sel.value && newsletters.length) sel.value = newsletters[0].slug;

    const chosen = newsletters.find((n) => n.slug === sel.value);
    const attachChk = document.getElementById("nlAttachFileCheck");
    if (chosen) {
      const sizeMb = (chosen.size_bytes || 0) / (1024 * 1024);
      const canAttach = sizeMb <= 18;
      if (attachChk) {
        attachChk.disabled = !canAttach;
        attachChk.checked = canAttach;
      }
      if (meta) {
        meta.innerHTML = `Selected: <strong>${esc(chosen.original_name)}</strong> · ${esc(chosen.size_label)} · ${canAttach ? "Will attach PDF directly + link" : "20+ MB: Hosted Download Link"} · <a href="${esc(chosen.download_url)}" target="_blank" rel="noopener" style="color:#86efac;">Open File</a>`;
      }
    } else if (meta) {
      meta.textContent = "No newsletter file uploaded yet.";
    }
  }

  async function uploadChunked(file, initData, progressBar, statusText) {
    const chunkSize = initData.chunk_bytes || 1572864;
    const totalChunks = Math.max(1, Math.ceil(file.size / chunkSize));
    for (let i = 0; i < totalChunks; i++) {
      const start = i * chunkSize;
      const end = Math.min(file.size, start + chunkSize);
      const fd = new FormData();
      fd.append("upload_id", initData.upload_id);
      fd.append("chunk_index", String(i));
      fd.append("chunk", file.slice(start, end), `${file.name}.part${i}`);
      const cr = await fetch("/api/announcements/newsletter/upload-chunk", { method: "POST", body: fd });
      const cd = await cr.json();
      if (!cr.ok) throw new Error(cd.error || `Chunk ${i + 1} failed`);
      const pct = Math.round(((i + 1) / totalChunks) * 100);
      if (progressBar) progressBar.style.width = `${pct}%`;
      if (statusText) statusText.textContent = `Uploading chunk ${i + 1}/${totalChunks} (${pct}%) — ${(end / (1024 * 1024)).toFixed(1)} / ${(file.size / (1024 * 1024)).toFixed(1)} MB`;
    }
    const compRes = await fetch("/api/announcements/newsletter/upload-complete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode: "chunked",
        upload_id: initData.upload_id,
        total_chunks: totalChunks,
        slug: initData.slug,
        filename: file.name,
        content_type: initData.content_type,
        storage_path: initData.storage_path,
        size_bytes: file.size,
      }),
    });
    const compData = await compRes.json();
    if (!compRes.ok) throw new Error(compData.error || "Could not finalize upload");
    return compData.asset;
  }

  function putWithProgress(url, file, contentType, progressBar, statusText) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", url, true);
      xhr.setRequestHeader("Content-Type", contentType || "application/octet-stream");
      xhr.upload.onprogress = (ev) => {
        if (!ev.lengthComputable) return;
        const pct = Math.round((ev.loaded / ev.total) * 100);
        if (progressBar) progressBar.style.width = `${pct}%`;
        if (statusText) statusText.textContent = `Uploading directly (${pct}%) — ${(ev.loaded / (1024 * 1024)).toFixed(1)} / ${(ev.total / (1024 * 1024)).toFixed(1)} MB`;
      };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) resolve();
        else reject(new Error(`Storage PUT status ${xhr.status}`));
      };
      xhr.onerror = () => reject(new Error("Direct cloud upload failed"));
      xhr.send(file);
    });
  }

  async function handleNewsletterFileUpload(file) {
    if (!file) return;
    const wrap = document.getElementById("nlUploadProgressWrap");
    const bar = document.getElementById("nlUploadProgressBar");
    const txt = document.getElementById("nlUploadStatusText");
    if (wrap) wrap.hidden = false;
    if (bar) bar.style.width = "4%";
    if (txt) txt.textContent = `Initializing upload for ${file.name} (${(file.size / (1024 * 1024)).toFixed(2)} MB)...`;

    try {
      const initRes = await fetch("/api/announcements/newsletter/upload-init", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename: file.name, size_bytes: file.size, content_type: file.type || "" }),
      });
      const initData = await initRes.json();
      if (!initRes.ok) throw new Error(initData.error || "Upload init failed");

      let savedAsset = null;
      if (initData.mode === "supabase_signed") {
        try {
          await putWithProgress(initData.upload_url, file, initData.content_type, bar, txt);
          const compRes = await fetch("/api/announcements/newsletter/upload-complete", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              mode: "supabase_signed",
              slug: initData.slug,
              filename: file.name,
              content_type: initData.content_type,
              storage_path: initData.storage_path,
              size_bytes: file.size,
            }),
          });
          const compData = await compRes.json();
          if (!compRes.ok) throw new Error(compData.error || "Finalize failed");
          savedAsset = compData.asset;
        } catch (putErr) {
          const fallbackRes = await fetch("/api/announcements/newsletter/upload-init", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ filename: file.name, size_bytes: file.size, content_type: file.type || "", force_chunked: true }),
          });
          const fallbackInit = await fallbackRes.json();
          if (fallbackRes.ok && fallbackInit.mode === "chunked") {
            savedAsset = await uploadChunked(file, fallbackInit, bar, txt);
          } else {
            throw putErr;
          }
        }
      } else {
        savedAsset = await uploadChunked(file, initData, bar, txt);
      }

      if (savedAsset) {
        newsletters = [savedAsset, ...newsletters.filter((n) => n.slug !== savedAsset.slug)];
        populateNewsletterSelect(savedAsset.slug);
        if (txt) txt.textContent = `Uploaded ${savedAsset.original_name} (${savedAsset.size_label}) cleanly!`;
        S().showToast(`Newsletter uploaded (${savedAsset.size_label})`);
      }
    } catch (err) {
      if (txt) txt.textContent = `Upload error: ${err.message}`;
      S().showToast(err.message || "Newsletter upload failed");
    }
  }

  // -------------------------------------------------------------------------
  // Typed Fields Builder (Tab 1 Poll-Based + Tab 2 Response Form-Based)
  // -------------------------------------------------------------------------
  function renderFieldSchemaBuilder(containerId, fieldsArr) {
    const el = document.getElementById(containerId);
    if (!el) return;
    el.innerHTML = "";
    fieldsArr.forEach((f, idx) => {
      const row = document.createElement("div");
      row.className = "poll-field-row";
      row.innerHTML = `
        <input type="text" class="js-f-label" value="${esc(f.label || "")}" placeholder="Attribute Name *" />
        <select class="js-f-type">
          <option value="string" ${f.type === "string" ? "selected" : ""}>String (Text)</option>
          <option value="phone" ${f.type === "phone" ? "selected" : ""}>Phone No</option>
          <option value="number" ${f.type === "number" ? "selected" : ""}>Number</option>
          <option value="email" ${f.type === "email" ? "selected" : ""}>Email ID</option>
          <option value="url" ${f.type === "url" ? "selected" : ""}>URL / Link</option>
          <option value="date" ${f.type === "date" ? "selected" : ""}>Date</option>
          <option value="select" ${f.type === "select" ? "selected" : ""}>Dropdown</option>
          <option value="textarea" ${f.type === "textarea" ? "selected" : ""}>Paragraph</option>
        </select>
        <input type="text" class="js-f-opts" value="${esc(f.options || "")}" placeholder="Options (comma-sep)" ${f.type === "select" ? "" : "hidden"} />
        <label style="font-size:11px;color:#cbd5e1;display:flex;align-items:center;gap:4px;">
          <input type="checkbox" class="js-f-req" ${f.required !== false ? "checked" : ""} /> Req
        </label>
        <button type="button" class="btn btn-ghost btn-sm js-f-del" title="Remove">✕</button>
      `;
      row.querySelector(".js-f-label").addEventListener("input", (e) => { f.label = e.target.value; });
      const optsInp = row.querySelector(".js-f-opts");
      row.querySelector(".js-f-type").addEventListener("change", (e) => {
        f.type = e.target.value;
        optsInp.hidden = f.type !== "select";
      });
      optsInp.addEventListener("input", (e) => { f.options = e.target.value; });
      row.querySelector(".js-f-req").addEventListener("change", (e) => { f.required = e.target.checked; });
      row.querySelector(".js-f-del").addEventListener("click", () => {
        if (fieldsArr.length <= 1) {
          S().showToast("Keep at least one response field.");
          return;
        }
        fieldsArr.splice(idx, 1);
        renderFieldSchemaBuilder(containerId, fieldsArr);
      });
      el.appendChild(row);
    });
  }

  function renderSelectorCards(mode, items, containerId, tokenInputId, selectedTok) {
    const container = document.getElementById(containerId);
    const tokInp = document.getElementById(tokenInputId);
    if (!container) return;
    if (tokInp) tokInp.value = selectedTok || "";
    const isForm = mode === "form";
    const addLabel = isForm ? "+ Add New Form" : "+ Add New Poll";
    const isNewMode = !selectedTok;

    container.innerHTML = "";
    const addCard = document.createElement("div");
    addCard.dataset.cardAdd = "1";
    addCard.style.cssText = isNewMode
      ? "cursor:pointer;border:1px dashed #00ea64;background:rgba(0,234,100,0.12);border-radius:9px;padding:8px 10px;display:flex;flex-direction:column;justify-content:center;align-items:center;gap:3px;min-height:54px;transition:border-color .15s,background .15s;"
      : "cursor:pointer;border:1px dashed rgba(34,197,94,0.38);background:rgba(4,20,12,0.45);border-radius:9px;padding:8px 10px;display:flex;flex-direction:column;justify-content:center;align-items:center;gap:3px;min-height:54px;transition:border-color .15s,background .15s;";
    addCard.innerHTML = `
      <span style="font-size:12px;font-weight:700;color:#86efac;">${addLabel}</span>
      <span style="font-size:10px;color:#94a3b8;">Click to create</span>
    `;
    addCard.addEventListener("click", () => {
      loadPollIntoEditor(mode, "");
      document.getElementById(isForm ? "formTitleInput" : "pollTitleInput")?.focus();
    });
    container.appendChild(addCard);

    items.forEach((p) => {
      const isSelected = p.token === selectedTok;
      const respCount = Number(p.total_responses || 0);
      const card = document.createElement("div");
      card.dataset.cardToken = p.token;
      card.style.cssText = isSelected
        ? "cursor:pointer;border:1px solid #00ea64;background:rgba(0,234,100,0.14);border-radius:9px;padding:8px 10px;display:flex;flex-direction:column;gap:5px;transition:border-color .15s,background .15s;"
        : "cursor:pointer;border:1px solid rgba(34,197,94,0.22);background:rgba(4,20,12,0.68);border-radius:9px;padding:8px 10px;display:flex;flex-direction:column;gap:5px;transition:border-color .15s,background .15s;";
      card.innerHTML = `
        <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:6px;">
          <span style="font-size:12px;font-weight:600;color:#f8fafc;line-height:1.25;word-break:break-word;">${esc(p.title || p.token)}</span>
          <button type="button" class="js-card-del" title="Delete" style="background:none;border:none;color:#94a3b8;cursor:pointer;font-size:12px;line-height:1;padding:0 2px;">✕</button>
        </div>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
          <span style="font-size:10px;color:#94a3b8;font-family:monospace;">${esc(p.token)}</span>
          <span style="font-size:10px;font-weight:700;padding:1px 6px;border-radius:999px;${respCount > 0 ? "background:rgba(0,234,100,0.22);color:#86efac;" : "background:rgba(148,163,184,0.14);color:#cbd5e1;"}">${respCount} resp</span>
        </div>
      `;
      card.querySelector(".js-card-del").addEventListener("click", async (ev) => {
        ev.stopPropagation();
        if (!window.confirm(`Delete "${p.title || p.token}" (${p.token}) and its responses?`)) return;
        const rDel = await fetch(`/api/polls/${encodeURIComponent(p.token)}`, { method: "DELETE" });
        if (rDel.ok) {
          const nextTok = tokInp?.value === p.token ? "" : (tokInp?.value || "");
          await refreshPollsMetadata(nextTok);
          if (!nextTok) loadPollIntoEditor(mode, "");
          S().showToast("Deleted cleanly");
        }
      });
      card.addEventListener("click", () => {
        loadPollIntoEditor(mode, p.token);
      });
      container.appendChild(card);
    });
  }

  function renderSelectorCards(mode, items, containerId, tokenInputId, selectedTok) {
    const container = document.getElementById(containerId);
    const tokInp = document.getElementById(tokenInputId);
    if (!container) return;
    if (tokInp) tokInp.value = selectedTok || "";
    const isForm = mode === "form";
    const addLabel = isForm ? "+ Add New Form" : "+ Add New Poll";
    const isNewMode = !selectedTok;

    container.innerHTML = "";
    const addCard = document.createElement("div");
    addCard.dataset.cardAdd = "1";
    addCard.style.cssText = isNewMode
      ? "cursor:pointer;border:1px dashed #00ea64;background:rgba(0,234,100,0.12);border-radius:9px;padding:8px 10px;display:flex;flex-direction:column;justify-content:center;align-items:center;gap:3px;min-height:54px;transition:border-color .15s,background .15s;"
      : "cursor:pointer;border:1px dashed rgba(34,197,94,0.38);background:rgba(4,20,12,0.45);border-radius:9px;padding:8px 10px;display:flex;flex-direction:column;justify-content:center;align-items:center;gap:3px;min-height:54px;transition:border-color .15s,background .15s;";
    addCard.innerHTML = `
      <span style="font-size:12px;font-weight:700;color:#86efac;">${addLabel}</span>
      <span style="font-size:10px;color:#94a3b8;">Click to create</span>
    `;
    addCard.addEventListener("click", () => {
      loadPollIntoEditor(mode, "");
      document.getElementById(isForm ? "formTitleInput" : "pollTitleInput")?.focus();
    });
    container.appendChild(addCard);

    items.forEach((p) => {
      const isSelected = p.token === selectedTok;
      const respCount = Number(p.total_responses || 0);
      const card = document.createElement("div");
      card.dataset.cardToken = p.token;
      card.style.cssText = isSelected
        ? "cursor:pointer;border:1px solid #00ea64;background:rgba(0,234,100,0.14);border-radius:9px;padding:8px 10px;display:flex;flex-direction:column;gap:5px;transition:border-color .15s,background .15s;"
        : "cursor:pointer;border:1px solid rgba(34,197,94,0.22);background:rgba(4,20,12,0.68);border-radius:9px;padding:8px 10px;display:flex;flex-direction:column;gap:5px;transition:border-color .15s,background .15s;";
      card.innerHTML = `
        <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:6px;">
          <span style="font-size:12px;font-weight:600;color:#f8fafc;line-height:1.25;word-break:break-word;">${esc(p.title || p.token)}</span>
          <button type="button" class="js-card-del" title="Delete" style="background:none;border:none;color:#94a3b8;cursor:pointer;font-size:12px;line-height:1;padding:0 2px;">✕</button>
        </div>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
          <span style="font-size:10px;color:#94a3b8;font-family:monospace;">${esc(p.token)}</span>
          <span style="font-size:10px;font-weight:700;padding:1px 6px;border-radius:999px;${respCount > 0 ? "background:rgba(0,234,100,0.22);color:#86efac;" : "background:rgba(148,163,184,0.14);color:#cbd5e1;"}">${respCount} resp</span>
        </div>
      `;
      card.querySelector(".js-card-del").addEventListener("click", async (ev) => {
        ev.stopPropagation();
        if (!window.confirm(`Delete "${p.title || p.token}" (${p.token}) and its responses?`)) return;
        const rDel = await fetch(`/api/polls/${encodeURIComponent(p.token)}`, { method: "DELETE" });
        if (rDel.ok) {
          const nextTok = tokInp?.value === p.token ? "" : (tokInp?.value || "");
          await refreshPollsMetadata(nextTok);
          if (!nextTok) loadPollIntoEditor(mode, "");
          S().showToast("Deleted cleanly");
        }
      });
      card.addEventListener("click", () => {
        loadPollIntoEditor(mode, p.token);
      });
      container.appendChild(card);
    });
  }

  async function refreshPollsMetadata(selectTok = "") {
    try {
      const res = await fetch("/api/polls");
      if (!res.ok) return;
      const data = await res.json();
      pollsList = data.polls || [];
      defaultPollFields = data.default_fields || [];

      const pollTokInp = document.getElementById("pollEditingToken");
      const formTokInp = document.getElementById("formEditingToken");

      const onlyPolls = pollsList.filter((p) => p.mode === "poll");
      const curPoll = (selectTok && onlyPolls.some((p) => p.token === selectTok))
        ? selectTok
        : ((pollTokInp?.value && onlyPolls.some((p) => p.token === pollTokInp.value)) ? pollTokInp.value : "");
      renderSelectorCards("poll", onlyPolls, "pollCardsList", "pollEditingToken", curPoll);

      const onlyForms = pollsList.filter((p) => p.mode === "form");
      const curForm = (selectTok && onlyForms.some((p) => p.token === selectTok))
        ? selectTok
        : ((formTokInp?.value && onlyForms.some((p) => p.token === formTokInp.value)) ? formTokInp.value : "");
      renderSelectorCards("form", onlyForms, "formCardsList", "formEditingToken", curForm);

      if (selectedRespToken !== "__all__" && !pollsList.some((p) => p.token === selectedRespToken)) {
        selectedRespToken = "__all__";
      }
      renderResponseWidgets(pollsList);
    } catch (_) {}
  }

  function renderResponseWidgets(items) {
    const box = document.getElementById("respFormWidgets");
    if (!box) return;
    const list = items || pollsList || [];
    const totalAllResp = list.reduce((sum, p) => sum + Number(p.total_responses || 0), 0);

    box.innerHTML = "";
    const allCard = document.createElement("div");
    allCard.dataset.respWidget = "__all__";
    const allActive = selectedRespToken === "__all__";
    allCard.style.cssText = allActive
      ? "cursor:pointer;border:1px solid #00ea64;background:rgba(0,234,100,0.16);border-radius:9px;padding:8px 10px;display:flex;flex-direction:column;justify-content:space-between;gap:5px;transition:border-color .15s,background .15s;"
      : "cursor:pointer;border:1px solid rgba(34,197,94,0.28);background:rgba(4,20,12,0.68);border-radius:9px;padding:8px 10px;display:flex;flex-direction:column;justify-content:space-between;gap:5px;transition:border-color .15s,background .15s;";
    allCard.innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
        <span style="font-size:12px;font-weight:700;color:#86efac;">All Together</span>
        <span style="font-size:10px;font-weight:700;padding:1px 6px;border-radius:999px;background:rgba(0,234,100,0.22);color:#86efac;">${totalAllResp} resp</span>
      </div>
      <span style="font-size:10px;color:#94a3b8;">${list.length} Poll(s) &amp; Form(s)</span>
    `;
    allCard.addEventListener("click", () => {
      selectedRespToken = "__all__";
      renderResponseWidgets(pollsList);
      loadPollResponses();
    });
    box.appendChild(allCard);

    list.forEach((p) => {
      const respCount = Number(p.total_responses || 0);
      const isAct = selectedRespToken === p.token;
      const isPoll = p.mode !== "form";
      const card = document.createElement("div");
      card.dataset.respWidget = p.token;
      card.style.cssText = isAct
        ? "cursor:pointer;border:1px solid #00ea64;background:rgba(0,234,100,0.16);border-radius:9px;padding:8px 10px;display:flex;flex-direction:column;justify-content:space-between;gap:5px;transition:border-color .15s,background .15s;"
        : "cursor:pointer;border:1px solid rgba(34,197,94,0.22);background:rgba(4,20,12,0.68);border-radius:9px;padding:8px 10px;display:flex;flex-direction:column;justify-content:space-between;gap:5px;transition:border-color .15s,background .15s;";
      card.innerHTML = `
        <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:6px;">
          <span style="font-size:12px;font-weight:600;color:#f8fafc;line-height:1.25;word-break:break-word;">${esc(p.title || p.token)}</span>
          <span style="font-size:10px;font-weight:700;padding:1px 6px;border-radius:999px;background:rgba(0,234,100,0.12);color:#86efac;flex-shrink:0;">${isPoll ? "Poll" : "Form"}</span>
        </div>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
          <span style="font-size:10px;color:#94a3b8;font-family:monospace;">${esc(p.token)}</span>
          <span style="font-size:10px;font-weight:700;padding:1px 6px;border-radius:999px;${respCount > 0 ? "background:rgba(0,234,100,0.22);color:#86efac;" : "background:rgba(148,163,184,0.14);color:#cbd5e1;"}">${respCount} resp</span>
        </div>
      `;
      card.addEventListener("click", () => {
        selectedRespToken = p.token;
        renderResponseWidgets(pollsList);
        loadPollResponses();
      });
      box.appendChild(card);
    });
  }

  function loadPollIntoEditor(mode, token) {
    const isForm = mode === "form";
    const found = pollsList.find((p) => p.token === token);
    const fieldsRef = isForm ? formBuilderFields : pollBuilderFields;
    const tokInp = document.getElementById(isForm ? "formEditingToken" : "pollEditingToken");
    const cardsEl = document.getElementById(isForm ? "formCardsList" : "pollCardsList");
    if (tokInp) tokInp.value = found ? found.token : "";
    if (cardsEl) {
      const addCardEl = cardsEl.querySelector("[data-card-add]");
      if (addCardEl) {
        addCardEl.style.borderColor = !found ? "#00ea64" : "rgba(34,197,94,0.38)";
        addCardEl.style.background = !found ? "rgba(0,234,100,0.12)" : "rgba(4,20,12,0.45)";
      }
      cardsEl.querySelectorAll("[data-card-token]").forEach((c) => {
        const active = Boolean(found && c.dataset.cardToken === found.token);
        c.style.borderColor = active ? "#00ea64" : "rgba(34,197,94,0.22)";
        c.style.background = active ? "rgba(0,234,100,0.14)" : "rgba(4,20,12,0.68)";
      });
    }
    if (!found) {
      document.getElementById(isForm ? "formTitleInput" : "pollTitleInput").value = "";
      document.getElementById(isForm ? "formDescInput" : "pollDescInput").value = "";
      document.getElementById(isForm ? "formNotifyEmailInput" : "pollNotifyEmailInput").value = "";
      document.getElementById(isForm ? "formNotifyCcInput" : "pollNotifyCcInput").value = "";
      document.getElementById(isForm ? "formUrlReadout" : "pollUrlReadout").textContent = "Fill details and click Save to generate public link.";
      fieldsRef.splice(0, fieldsRef.length, ...defaultPollFields.map((f) => ({ ...f })));
      renderFieldSchemaBuilder(isForm ? "formFieldsBuilder" : "pollFieldsBuilder", fieldsRef);
      return;
    }
    document.getElementById(isForm ? "formTitleInput" : "pollTitleInput").value = found.title || "";
    document.getElementById(isForm ? "formDescInput" : "pollDescInput").value = found.description || "";
    if (!isForm) {
      document.getElementById("pollYesLabelInput").value = found.yes_label || "Yes, Count Me In";
      document.getElementById("pollNoLabelInput").value = found.no_label || "No, Not Right Now";
    }
    document.getElementById(isForm ? "formNotifyEmailInput" : "pollNotifyEmailInput").value = found.notify_email || "";
    document.getElementById(isForm ? "formNotifyCcInput" : "pollNotifyCcInput").value = found.notify_cc || "";
    document.getElementById(isForm ? "formUrlReadout" : "pollUrlReadout").innerHTML =
      `Public Link: <a href="${esc(found.public_url)}" target="_blank" rel="noopener" style="color:#86efac;">${esc(found.public_url)}</a> · ${found.total_responses || 0} response(s)`;
    fieldsRef.splice(0, fieldsRef.length, ...(found.fields_json || defaultPollFields).map((f) => ({ ...f })));
    renderFieldSchemaBuilder(isForm ? "formFieldsBuilder" : "pollFieldsBuilder", fieldsRef);
  }

  async function savePollOrForm(mode) {
    const isForm = mode === "form";
    const tok = document.getElementById(isForm ? "formEditingToken" : "pollEditingToken")?.value || "";
    const existing = pollsList.find((p) => p.token === tok);
    const payload = {
      token: tok,
      mode,
      title: document.getElementById(isForm ? "formTitleInput" : "pollTitleInput").value,
      description: document.getElementById(isForm ? "formDescInput" : "pollDescInput").value,
      notify_email: document.getElementById(isForm ? "formNotifyEmailInput" : "pollNotifyEmailInput").value,
      notify_cc: document.getElementById(isForm ? "formNotifyCcInput" : "pollNotifyCcInput").value,
      batch_size: existing?.batch_size || 20,
      fields: isForm ? formBuilderFields : pollBuilderFields,
    };
    if (!isForm) {
      payload.yes_label = document.getElementById("pollYesLabelInput").value;
      payload.no_label = document.getElementById("pollNoLabelInput").value;
    }
    const res = await fetch("/api/polls", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      S().showToast(data.error || "Could not save Poll/Form");
      return null;
    }
    await refreshPollsMetadata(data.poll.token);
    loadPollIntoEditor(mode, data.poll.token);
    S().showToast(`Saved ${isForm ? "Response Form" : "Poll"}: ${data.poll.title}`);
    return data.poll;
  }

  async function attachPollOrFormToEmail(mode) {
    const saved = await savePollOrForm(mode);
    if (!saved) return;
    document.getElementById("annActionLabel").value = mode === "form" ? "Fill Response Form" : "Vote Yes / No Here";
    document.getElementById("annActionUrl").value = saved.public_url;
    setAnnSubtab("compose");
    refreshAnnouncementPreview();
    S().showToast("Link & Corner QR attached to Announcement Email!");
  }

  async function loadPollResponses() {
    const tok = selectedRespToken || "__all__";
    const summaryEl = document.getElementById("respSummaryStrip");
    const thead = document.getElementById("respTableHead");
    const tbody = document.getElementById("respTableBody");
    const digestBtn = document.getElementById("btnSendPollPendingNow");
    if (!thead || !tbody) return;

    if (tok === "__all__") {
      if (digestBtn) digestBtn.hidden = true;
      const res = await fetch("/api/polls/all-responses");
      const data = await res.json();
      if (!res.ok) {
        if (summaryEl) summaryEl.textContent = data.error || "Failed to load responses";
        return;
      }
      const groups = data.groups || [];
      if (groups.length) {
        pollsList = groups.map((g) => ({
          ...(g.poll || {}),
          total_responses: Number(g.total || 0),
          eligible_count: Number(g.eligible_total || 0),
          pending_count: Number(g.pending_for_batch || 0),
        }));
        renderResponseWidgets(pollsList);
      }
      const flatRows = [];
      groups.forEach((g) => {
        const poll = g.poll || {};
        const fields = g.fields || poll.fields_json || [];
        (g.responses || []).forEach((r) => {
          flatRows.push({ poll, fields, r });
        });
      });
      // Sort newest submission first across all forms
      flatRows.sort((a, b) => String(b.r.created_at || "").localeCompare(String(a.r.created_at || "")));
      lastCombinedExportRows = flatRows;

      if (summaryEl) {
        summaryEl.textContent = `Showing ${flatRows.length} response(s) together across ${data.total_forms || groups.length} Poll(s) & Form(s). Click any widget above to filter.`;
      }
      thead.innerHTML = "<tr><th>Form / Poll</th><th>Choice</th><th>Respondent Details</th><th>Time</th></tr>";
      tbody.innerHTML = flatRows.length
        ? flatRows.map(({ poll, fields, r }) => {
            const ans = r.answers_json || {};
            const isPoll = poll.mode !== "form";
            const detailsParts = fields
              .map((f) => {
                const v = (ans[f.key] || (f.key === "note" ? ans.note : "") || "").toString().trim();
                return v ? `<span style="color:#94a3b8;">${esc(f.label)}:</span> ${esc(v)}` : "";
              })
              .filter(Boolean)
              .join("<br>");
            return `<tr>
              <td>
                <span style="font-size:10px;font-weight:700;padding:1px 6px;border-radius:999px;background:rgba(0,234,100,0.14);color:#86efac;">${isPoll ? "Poll" : "Form"}</span>
                <strong>${esc(poll.title || poll.token)}</strong><br>
                <span style="font-size:10px;color:#94a3b8;font-family:monospace;">${esc(poll.token)}</span>
              </td>
              <td><strong>${esc(r.choice || "Submitted")}</strong></td>
              <td style="font-size:12px;line-height:1.45;">${detailsParts || esc(r.respondent_email || "-")}</td>
              <td style="white-space:nowrap;">${esc(r.created_at || "")}</td>
            </tr>`;
          }).join("")
        : '<tr><td colspan="4" style="color:#94a3b8;padding:12px;">No responses submitted yet across any Poll or Form.</td></tr>';
      return;
    }

    if (digestBtn) digestBtn.hidden = false;
    const res = await fetch(`/api/polls/${encodeURIComponent(tok)}/responses`);
    const data = await res.json();
    if (!res.ok) {
      if (summaryEl) summaryEl.textContent = data.error || "Failed to load responses";
      return;
    }
    const poll = data.poll || {};
    const rows = data.responses || [];
    const fields = poll.fields_json || [];
    const isPoll = poll.mode !== "form";
    const errNote = poll.last_digest_error ? ` · Last email warning: ${poll.last_digest_error}` : "";
    if (summaryEl) {
      summaryEl.textContent = `${poll.title || tok} (${tok}) · ${data.total || 0} response(s) · Click "All Together" widget to view combined table${errNote}`;
    }
    thead.innerHTML = `<tr>${isPoll ? "<th>Choice</th>" : ""}${fields.map((f) => `<th>${esc(f.label)}</th>`).join("")}<th>Time</th></tr>`;
    tbody.innerHTML = rows.length
      ? rows.map((r) => {
          const ans = r.answers_json || {};
          const choiceCell = isPoll ? `<td><strong>${esc(r.choice)}</strong></td>` : "";
          const fieldCells = fields.map((f) => `<td>${esc(ans[f.key] || (f.key === "note" ? ans.note : "") || "-")}</td>`).join("");
          return `<tr>${choiceCell}${fieldCells}<td style="white-space:nowrap;">${esc(r.created_at || "")}</td></tr>`;
        }).join("")
      : `<tr><td colspan="${fields.length + (isPoll ? 2 : 1)}" style="color:#94a3b8;padding:12px;">No submissions yet for ${esc(poll.title || tok)}.</td></tr>`;
  }

  // -------------------------------------------------------------------------
  // Dispatch + Saved Email Templates
  // -------------------------------------------------------------------------
  async function dispatchBatched({ mode, category, greetingTpl, subject, body, actionLabel, actionUrl, includeLogo, cc, ccCampusCrew, newsletterSlug, attachFile, recipients, btn, wrapId, barId, txtId, logId }) {
    if (!recipients.length) {
      S().showToast("Add at least one valid recipient.");
      return;
    }
    const wrap = document.getElementById(wrapId);
    const bar = document.getElementById(barId);
    const txt = document.getElementById(txtId);
    const logEl = document.getElementById(logId);
    const origLabel = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Sending...";
    if (wrap) wrap.hidden = false;
    if (bar) bar.style.width = "5%";
    if (logEl) logEl.innerHTML = "";

    const batchId = `${mode === "newsletter" ? "nl" : "ann"}-${Date.now()}`;
    const chunkSize = 15;
    let totalSent = 0;
    let totalFailed = 0;

    try {
      for (let i = 0; i < recipients.length; i += chunkSize) {
        const slice = recipients.slice(i, i + chunkSize);
        if (txt) txt.textContent = `Sending ${Math.min(i + slice.length, recipients.length)} / ${recipients.length}...`;
        const res = await fetch("/api/announcements/send-batch", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            mode,
            category,
            batch_id: batchId,
            greeting_tpl: greetingTpl || "",
            subject,
            body,
            action_label: actionLabel || "",
            action_url: actionUrl || "",
            include_logo: Boolean(includeLogo),
            cc: cc || "",
            cc_campus_crew: Boolean(ccCampusCrew),
            newsletter_slug: newsletterSlug || "",
            attach_file: Boolean(attachFile),
            recipients: slice,
            smtp: collectSmtp(),
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Dispatch failed");
        totalSent += data.sent_count || 0;
        totalFailed += data.failed_count || 0;
        (data.results || []).forEach((r) => {
          if (!logEl) return;
          const item = document.createElement("div");
          item.className = "db-mini-item";
          item.innerHTML = `
            <div class="db-mini-item-top">
              <span>${esc(r.name)} (${esc(r.email)})</span>
              <span>${r.ok ? "Sent" : "Failed"}</span>
            </div>
            ${r.error ? `<div class="db-mini-item-sub">${esc(r.error)}</div>` : ""}
          `;
          logEl.appendChild(item);
        });
        const pct = Math.round((Math.min(i + slice.length, recipients.length) / recipients.length) * 100);
        if (bar) bar.style.width = `${pct}%`;
      }
      if (txt) txt.textContent = `Done: ${totalSent} sent · ${totalFailed} failed`;
      S().showToast(`${mode === "newsletter" ? "Newsletter" : "Announcement"} sent: ${totalSent} ok, ${totalFailed} failed`);
    } catch (err) {
      if (txt) txt.textContent = `Error: ${err.message}`;
      S().showToast(err.message || "Send failed");
    } finally {
      btn.disabled = false;
      btn.textContent = origLabel;
    }
  }

  function renderRecentLogs(logElId, campaigns, filterMode) {
    const el = document.getElementById(logElId);
    if (!el) return;
    const rows = (campaigns || []).filter((c) => c.mode === filterMode).slice(0, 8);
    if (!rows.length) {
      el.innerHTML = `<div class="empty-hint">No ${filterMode === "newsletter" ? "newsletter" : "announcement"} deliveries yet.</div>`;
      return;
    }
    el.innerHTML = rows.map((c) => `
      <div class="db-mini-item">
        <div class="db-mini-item-top">
          <span>${esc(c.subject || c.category || filterMode)}</span>
          <span>${c.sent_count || 0}/${c.total_count || 0} sent</span>
        </div>
        <div class="db-mini-item-sub">${esc(c.category || filterMode)} · By ${esc(c.sent_by || "studio")} · ${esc(c.created_at || "")}</div>
      </div>
    `).join("");
  }

  async function refreshScopeEmailTemplates(scope, selId, selectSlug = "") {
    try {
      const res = await fetch(`/api/email-templates?scope=${encodeURIComponent(scope)}`);
      if (!res.ok) return;
      const data = await res.json();
      const rows = data.templates || [];
      savedEmailTemplates = [...savedEmailTemplates.filter((t) => t.scope !== scope), ...rows];
      const sel = document.getElementById(selId);
      if (!sel) return;
      const prev = selectSlug || sel.value;
      const label = scope === "newsletter" ? "Saved Newsletter Template" : "Saved Announcement Template";
      sel.innerHTML = `<option value="">-- Load ${label} --</option>` +
        rows.map((t) => `<option value="${esc(t.slug)}">${esc(t.name)}</option>`).join("");
      if (prev && rows.some((t) => t.slug === prev)) sel.value = prev;
    } catch (_) {}
  }

  async function saveScopeEmailTemplate(scope, selId) {
    const suggested = document.getElementById(selId)?.selectedOptions?.[0]?.textContent || "";
    const name = window.prompt("Enter a Name to save this Email Template:", suggested.startsWith("--") ? "" : suggested);
    if (!name || !name.trim()) return;
    const isAnn = scope === "announcement";
    const res = await fetch("/api/email-templates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: name.trim(),
        scope,
        category: isAnn ? activeCategory : "newsletter",
        subject: document.getElementById(isAnn ? "annSubjectInput" : "nlSubjectInput").value,
        body: document.getElementById(isAnn ? "annBodyInput" : "nlBodyInput").value,
        cc: document.getElementById(isAnn ? "annCcInput" : "nlCcInput")?.value || "",
        cc_campus_crew: Boolean(document.getElementById(isAnn ? "annCcCampusCrewCheck" : "nlCcCampusCrewCheck")?.checked),
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      S().showToast(data.error || "Could not save email template");
      return;
    }
    await refreshScopeEmailTemplates(scope, selId, data.template?.slug || "");
    S().showToast(`Saved Email Template "${name.trim()}"`);
  }

  async function deleteScopeEmailTemplate(scope, selId) {
    const slug = document.getElementById(selId)?.value;
    if (!slug) return;
    const res = await fetch(`/api/email-templates/${encodeURIComponent(slug)}`, { method: "DELETE" });
    if (res.ok) {
      await refreshScopeEmailTemplates(scope, selId, "");
      S().showToast("Saved template deleted");
    }
  }

  function applyScopeEmailTemplate(scope, slug) {
    const tpl = savedEmailTemplates.find((t) => t.slug === slug && t.scope === scope);
    if (!tpl) return;
    const isAnn = scope === "announcement";
    if (isAnn && tpl.category) applyCategoryPreset(tpl.category, false);
    document.getElementById(isAnn ? "annSubjectInput" : "nlSubjectInput").value = tpl.subject || "";
    document.getElementById(isAnn ? "annBodyInput" : "nlBodyInput").value = tpl.body || "";
    const ccEl = document.getElementById(isAnn ? "annCcInput" : "nlCcInput");
    const chkEl = document.getElementById(isAnn ? "annCcCampusCrewCheck" : "nlCcCampusCrewCheck");
    if (ccEl) ccEl.value = tpl.cc || "";
    if (chkEl) chkEl.checked = Boolean(tpl.cc_campus_crew);
    if (isAnn) refreshAnnouncementPreview();
    S().showToast(`Loaded template: ${tpl.name}`);
  }

  async function loadTab(tabKey) {
    try {
      const res = await fetch("/api/announcements/meta");
      if (!res.ok) return;
      const data = await res.json();
      categories = data.categories || [];
      topicPresets = data.topic_presets || [];
      newsletters = data.newsletters || [];
      pollsList = data.polls || [];
      defaultPollFields = data.default_poll_fields || [];

      if (tabKey === "announcements") {
        applyCategoryPreset(activeCategory, false);
        renderRecipientTable("annRecipientsBody", "annBulkStats", annRows, true);
        renderRecentLogs("annSendLogList", data.campaigns || [], "announcement");
        refreshScopeEmailTemplates("announcement", "annSavedEmailSelect");
        await refreshPollsMetadata();
        if (!pollBuilderFields.length) pollBuilderFields = defaultPollFields.map((f) => ({ ...f }));
        if (!formBuilderFields.length) formBuilderFields = defaultPollFields.map((f) => ({ ...f }));
        renderFieldSchemaBuilder("pollFieldsBuilder", pollBuilderFields);
        renderFieldSchemaBuilder("formFieldsBuilder", formBuilderFields);
      } else if (tabKey === "newsletter") {
        populateNewsletterSelect();
        renderRecipientTable("nlRecipientsBody", "nlBulkStats", nlRows, false);
        renderRecentLogs("nlSendLogList", data.campaigns || [], "newsletter");
        refreshScopeEmailTemplates("newsletter", "nlSavedEmailSelect");
      }
      const cap = document.getElementById("nlUploadCapBadge");
      if (cap && data.max_upload_mb) cap.textContent = `Max ${data.max_upload_mb} MB`;
    } catch (_) {}
  }

  // Event bindings
  document.getElementById("btnOpenAnnouncementsModal")?.addEventListener("click", () => {
    S().openModal("announcementsModal");
    setAnnSubtab("compose");
    if (S().withSectionSuspense) {
      S().withSectionSuspense(
        [{ el: document.getElementById("annSendLogList"), variant: "cards", count: 2 }],
        () => loadTab("announcements"),
        S().SUSPENSE_LOAD_MS || 2000
      );
    } else {
      loadTab("announcements");
    }
  });

  document.getElementById("btnOpenNewsletterModal")?.addEventListener("click", () => {
    S().openModal("newsletterModal");
    if (S().withSectionSuspense) {
      S().withSectionSuspense(
        [{ el: document.getElementById("nlSendLogList"), variant: "cards", count: 2 }],
        () => loadTab("newsletter"),
        S().SUSPENSE_LOAD_MS || 2000
      );
    } else {
      loadTab("newsletter");
    }
  });

  document.querySelectorAll("[data-ann-subtab]").forEach((b) => {
    b.addEventListener("click", () => setAnnSubtab(b.dataset.annSubtab));
  });

  document.querySelectorAll("[data-ann-cat]").forEach((b) => {
    b.addEventListener("click", () => applyCategoryPreset(b.dataset.annCat, true));
  });

  document.getElementById("annTopicPresetSelect")?.addEventListener("change", (e) => {
    const p = topicPresets.find((t) => t.key === e.target.value);
    if (!p) return;
    document.getElementById("annSubjectInput").value = activeCategory === "test" ? `[TEST] ${p.default_subject}` : p.default_subject;
    document.getElementById("annBodyInput").value = p.default_body;
    refreshAnnouncementPreview();
  });

  document.getElementById("btnAnnModeSimple")?.addEventListener("click", () => {
    annMode = "simple";
    document.getElementById("btnAnnModeSimple").classList.add("active");
    document.getElementById("btnAnnModeBulk").classList.remove("active");
    document.getElementById("annSimpleBox").hidden = false;
    document.getElementById("annBulkBox").hidden = true;
  });
  document.getElementById("btnAnnModeBulk")?.addEventListener("click", () => {
    annMode = "bulk";
    document.getElementById("btnAnnModeBulk").classList.add("active");
    document.getElementById("btnAnnModeSimple").classList.remove("active");
    document.getElementById("annSimpleBox").hidden = true;
    document.getElementById("annBulkBox").hidden = false;
    renderRecipientTable("annRecipientsBody", "annBulkStats", annRows, true);
  });

  document.getElementById("btnAnnLoadStored")?.addEventListener("click", async () => {
    const group = document.getElementById("annStoredGroupSelect")?.value || "all";
    const btn = document.getElementById("btnAnnLoadStored");
    btn.disabled = true;
    try {
      const res = await fetch(`/api/announcements/stored-recipients?group=${encodeURIComponent(group)}`);
      const data = await res.json();
      if (!res.ok) {
        S().showToast(data.error || "Could not load stored recipients");
        return;
      }
      const loaded = (data.rows || []).map((r) => ({ name: r.name, email: r.email, university: r.university || "" }));
      const existing = annRows.filter((r) => (r.name || "").trim() || (r.email || "").trim());
      const seen = new Set(existing.map((r) => (r.email || "").trim().toLowerCase()));
      const merged = [...existing];
      loaded.forEach((r) => {
        if (!seen.has(r.email.toLowerCase())) {
          seen.add(r.email.toLowerCase());
          merged.push(r);
        }
      });
      annRows.splice(0, annRows.length, ...(merged.length ? merged : [{ name: "", email: "", university: "" }]));
      renderRecipientTable("annRecipientsBody", "annBulkStats", annRows, true);
      S().showToast(`Loaded ${loaded.length} stored Campus Ambassadors / Crew members`);
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("btnAnnBulkAddRow")?.addEventListener("click", () => {
    annRows.push({ name: "", email: "", university: "" });
    renderRecipientTable("annRecipientsBody", "annBulkStats", annRows, true);
  });
  document.getElementById("btnAnnBulkClear")?.addEventListener("click", () => {
    annRows = [{ name: "", email: "", university: "" }];
    renderRecipientTable("annRecipientsBody", "annBulkStats", annRows, true);
  });
  document.getElementById("btnAnnBulkApplyPaste")?.addEventListener("click", () => {
    const box = document.getElementById("annBulkPasteBox");
    importRecipientText(box.value, annRows, "annRecipientsBody", "annBulkStats", true);
    box.value = "";
  });
  document.getElementById("annBulkFileInput")?.addEventListener("change", (ev) => {
    const file = ev.target.files && ev.target.files[0];
    if (file) importRecipientFile(file, annRows, "annRecipientsBody", "annBulkStats", true);
    ev.target.value = "";
  });

  document.querySelectorAll(".ann-md-toolbar .js-md-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.closest(".ann-md-toolbar")?.dataset?.mdTarget;
      if (targetId) applyMarkdownToTextarea(targetId, btn.dataset.md);
    });
  });

  let previewDebounce = null;
  ["annSubjectInput", "annGreetingInput", "annBodyInput", "annActionLabel", "annActionUrl", "annSimpleName", "annSimpleUniversity", "annCcInput"].forEach((id) => {
    document.getElementById(id)?.addEventListener("input", () => {
      clearTimeout(previewDebounce);
      previewDebounce = setTimeout(refreshAnnouncementPreview, 250);
    });
  });
  document.getElementById("annCcCampusCrewCheck")?.addEventListener("change", refreshAnnouncementPreview);
  document.getElementById("annIncludeLogoCheck")?.addEventListener("change", refreshAnnouncementPreview);
  document.getElementById("btnAnnPreview")?.addEventListener("click", refreshAnnouncementPreview);

  document.getElementById("btnAnnSend")?.addEventListener("click", () => {
    const recipients = annMode === "simple"
      ? [{
          name: document.getElementById("annSimpleName").value.trim(),
          email: document.getElementById("annSimpleEmail").value.trim().toLowerCase(),
          university: (document.getElementById("annSimpleUniversity")?.value || "").trim(),
        }].filter((r) => r.name && isEmail(r.email))
      : cleanValidRecipients(annRows);
    dispatchBatched({
      mode: "announcement",
      category: activeCategory,
      greetingTpl: document.getElementById("annGreetingInput")?.value || "",
      subject: document.getElementById("annSubjectInput").value,
      body: document.getElementById("annBodyInput").value,
      actionLabel: document.getElementById("annActionLabel").value,
      actionUrl: document.getElementById("annActionUrl").value,
      includeLogo: Boolean(document.getElementById("annIncludeLogoCheck")?.checked),
      cc: document.getElementById("annCcInput")?.value || "",
      ccCampusCrew: Boolean(document.getElementById("annCcCampusCrewCheck")?.checked),
      recipients,
      btn: document.getElementById("btnAnnSend"),
      wrapId: "annProgressWrap",
      barId: "annProgressBar",
      txtId: "annProgressText",
      logId: "annSendLogList",
    });
  });

  // Poll & Form builder events (Widget Cards + Editor)
  document.getElementById("btnNewPollDraft")?.addEventListener("click", () => {
    const tokInp = document.getElementById("pollEditingToken");
    if (tokInp) tokInp.value = "";
    loadPollIntoEditor("poll", "");
  });
  document.getElementById("btnNewFormDraft")?.addEventListener("click", () => {
    const tokInp = document.getElementById("formEditingToken");
    if (tokInp) tokInp.value = "";
    loadPollIntoEditor("form", "");
  });
  document.getElementById("btnAddPollField")?.addEventListener("click", () => {
    pollBuilderFields.push({ key: `field_${pollBuilderFields.length + 1}`, label: "", type: "string", required: true, options: "" });
    renderFieldSchemaBuilder("pollFieldsBuilder", pollBuilderFields);
  });
  document.getElementById("btnAddFormField")?.addEventListener("click", () => {
    formBuilderFields.push({ key: `attr_${formBuilderFields.length + 1}`, label: "", type: "string", required: true, options: "" });
    renderFieldSchemaBuilder("formFieldsBuilder", formBuilderFields);
  });
  document.getElementById("btnSavePoll")?.addEventListener("click", () => savePollOrForm("poll"));
  document.getElementById("btnSaveForm")?.addEventListener("click", () => savePollOrForm("form"));
  document.getElementById("btnUsePollInEmail")?.addEventListener("click", () => attachPollOrFormToEmail("poll"));
  document.getElementById("btnUseFormInEmail")?.addEventListener("click", () => attachPollOrFormToEmail("form"));

  async function handleDeletePollOrForm(mode) {
    const tokInpId = mode === "form" ? "formEditingToken" : "pollEditingToken";
    const tok = document.getElementById(tokInpId)?.value;
    if (!tok) {
      S().showToast("Select a card above first to delete.");
      return;
    }
    if (!window.confirm("Delete this Poll / Form and its collected responses?")) return;
    const res = await fetch(`/api/polls/${encodeURIComponent(tok)}`, { method: "DELETE" });
    if (res.ok) {
      const tokInp = document.getElementById(tokInpId);
      if (tokInp) tokInp.value = "";
      await refreshPollsMetadata("");
      loadPollIntoEditor(mode, "");
      S().showToast("Deleted cleanly");
    }
  }
  document.getElementById("btnDeletePoll")?.addEventListener("click", () => handleDeletePollOrForm("poll"));
  document.getElementById("btnDeleteForm")?.addEventListener("click", () => handleDeletePollOrForm("form"));

  document.getElementById("btnRefreshPollResponses")?.addEventListener("click", async () => {
    await refreshPollsMetadata();
    await loadPollResponses();
  });
  document.getElementById("btnExportPollCsv")?.addEventListener("click", () => {
    const tok = selectedRespToken || "__all__";
    if (tok !== "__all__") {
      window.location.href = `/api/polls/${encodeURIComponent(tok)}/export.csv`;
      return;
    }
    if (!lastCombinedExportRows.length) {
      S().showToast("No responses available to export yet.");
      return;
    }
    const csvCell = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const lines = ["Form Title,Token,Type,Choice,Respondent Email,Details,Time"];
    lastCombinedExportRows.forEach(({ poll, fields, r }) => {
      const ans = r.answers_json || {};
      const detail = fields.map((f) => `${f.label}: ${ans[f.key] || ""}`).filter(Boolean).join(" | ");
      lines.push([
        csvCell(poll.title || poll.token),
        csvCell(poll.token),
        csvCell(poll.mode || "poll"),
        csvCell(r.choice || "Submitted"),
        csvCell(r.respondent_email || ""),
        csvCell(detail),
        csvCell(r.created_at || ""),
      ].join(","));
    });
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "all_poll_form_responses.csv";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  });
  document.getElementById("btnSendPollPendingNow")?.addEventListener("click", async () => {
    const tok = selectedRespToken || "__all__";
    if (!tok || tok === "__all__") return;
    const btn = document.getElementById("btnSendPollPendingNow");
    btn.disabled = true;
    try {
      const res = await fetch(`/api/polls/${encodeURIComponent(tok)}/send-pending`, { method: "POST" });
      const data = await res.json();
      S().showToast(res.ok ? (data.message || "Digest sent") : (data.error || "Digest failed"));
      loadPollResponses();
    } finally {
      btn.disabled = false;
    }
  });

  // Newsletter bindings (Simple Send & Bulk Send + 20+ MB File ONLY)
  document.getElementById("btnNlTogglePreview")?.addEventListener("click", () => {
    const frame = document.getElementById("nlPreviewFrame");
    const btn = document.getElementById("btnNlTogglePreview");
    if (!frame) return;
    frame.hidden = !frame.hidden;
    if (btn) btn.textContent = frame.hidden ? "Preview Email" : "Hide Preview";
    if (!frame.hidden) refreshNewsletterPreview();
  });
  ["nlSubjectInput", "nlBodyInput", "nlSimpleName", "nlAssetSelect", "nlAttachFileCheck"].forEach((id) => {
    document.getElementById(id)?.addEventListener("input", refreshNewsletterPreview);
    document.getElementById(id)?.addEventListener("change", refreshNewsletterPreview);
  });

  document.getElementById("btnNlModeSimple")?.addEventListener("click", () => {
    nlMode = "simple";
    document.getElementById("btnNlModeSimple").classList.add("active");
    document.getElementById("btnNlModeBulk").classList.remove("active");
    document.getElementById("nlSimpleBox").hidden = false;
    document.getElementById("nlBulkBox").hidden = true;
  });
  document.getElementById("btnNlModeBulk")?.addEventListener("click", () => {
    nlMode = "bulk";
    document.getElementById("btnNlModeBulk").classList.add("active");
    document.getElementById("btnNlModeSimple").classList.remove("active");
    document.getElementById("nlSimpleBox").hidden = true;
    document.getElementById("nlBulkBox").hidden = false;
    renderRecipientTable("nlRecipientsBody", "nlBulkStats", nlRows, false);
  });

  document.getElementById("nlFileInput")?.addEventListener("change", (ev) => {
    const file = ev.target.files && ev.target.files[0];
    if (file) handleNewsletterFileUpload(file);
    ev.target.value = "";
  });
  const dropzone = document.getElementById("nlDropzone");
  if (dropzone) {
    ["dragenter", "dragover"].forEach((evt) =>
      dropzone.addEventListener(evt, (e) => { e.preventDefault(); dropzone.classList.add("drag-over"); })
    );
    ["dragleave", "drop"].forEach((evt) =>
      dropzone.addEventListener(evt, (e) => { e.preventDefault(); dropzone.classList.remove("drag-over"); })
    );
    dropzone.addEventListener("drop", (e) => {
      const file = e.dataTransfer?.files?.[0];
      if (file) handleNewsletterFileUpload(file);
    });
  }

  document.getElementById("nlAssetSelect")?.addEventListener("change", () => populateNewsletterSelect());
  document.getElementById("btnDeleteNlAsset")?.addEventListener("click", async () => {
    const slug = document.getElementById("nlAssetSelect")?.value;
    if (!slug) return;
    if (!window.confirm("Delete this uploaded newsletter file?")) return;
    const res = await fetch(`/api/announcements/newsletter/${encodeURIComponent(slug)}`, { method: "DELETE" });
    if (res.ok) {
      newsletters = newsletters.filter((n) => n.slug !== slug);
      populateNewsletterSelect();
      S().showToast("Newsletter file deleted");
    }
  });

  document.getElementById("btnNlBulkAddRow")?.addEventListener("click", () => {
    nlRows.push({ name: "", email: "" });
    renderRecipientTable("nlRecipientsBody", "nlBulkStats", nlRows, false);
  });
  document.getElementById("btnNlBulkClear")?.addEventListener("click", () => {
    nlRows = [{ name: "", email: "" }];
    renderRecipientTable("nlRecipientsBody", "nlBulkStats", nlRows, false);
  });
  document.getElementById("btnNlBulkApplyPaste")?.addEventListener("click", () => {
    const box = document.getElementById("nlBulkPasteBox");
    importRecipientText(box.value, nlRows, "nlRecipientsBody", "nlBulkStats", false);
    box.value = "";
  });
  document.getElementById("nlBulkFileInput")?.addEventListener("change", (ev) => {
    const file = ev.target.files && ev.target.files[0];
    if (file) importRecipientFile(file, nlRows, "nlRecipientsBody", "nlBulkStats", false);
    ev.target.value = "";
  });
  document.getElementById("btnNlSend")?.addEventListener("click", () => {
    const slug = document.getElementById("nlAssetSelect")?.value || "";
    if (!slug) {
      S().showToast("Upload or select a Newsletter file first.");
      return;
    }
    const recipients = nlMode === "simple"
      ? [{ name: document.getElementById("nlSimpleName").value.trim(), email: document.getElementById("nlSimpleEmail").value.trim().toLowerCase() }].filter((r) => r.name && isEmail(r.email))
      : cleanValidRecipients(nlRows);
    dispatchBatched({
      mode: "newsletter",
      category: "newsletter",
      subject: document.getElementById("nlSubjectInput").value,
      body: document.getElementById("nlBodyInput").value,
      newsletterSlug: slug,
      attachFile: document.getElementById("nlAttachFileCheck")?.checked,
      cc: document.getElementById("nlCcInput")?.value || "",
      ccCampusCrew: Boolean(document.getElementById("nlCcCampusCrewCheck")?.checked),
      recipients,
      btn: document.getElementById("btnNlSend"),
      wrapId: "nlSendProgressWrap",
      barId: "nlSendProgressBar",
      txtId: "nlSendProgressText",
      logId: "nlSendLogList",
    });
  });

  document.getElementById("annSavedEmailSelect")?.addEventListener("change", (e) => {
    if (e.target.value) applyScopeEmailTemplate("announcement", e.target.value);
  });
  document.getElementById("btnSaveAnnEmailTpl")?.addEventListener("click", () => saveScopeEmailTemplate("announcement", "annSavedEmailSelect"));
  document.getElementById("btnDeleteAnnEmailTpl")?.addEventListener("click", () => deleteScopeEmailTemplate("announcement", "annSavedEmailSelect"));

  document.getElementById("nlSavedEmailSelect")?.addEventListener("change", (e) => {
    if (e.target.value) applyScopeEmailTemplate("newsletter", e.target.value);
  });
  document.getElementById("btnSaveNlEmailTpl")?.addEventListener("click", () => saveScopeEmailTemplate("newsletter", "nlSavedEmailSelect"));
  document.getElementById("btnDeleteNlEmailTpl")?.addEventListener("click", () => deleteScopeEmailTemplate("newsletter", "nlSavedEmailSelect"));

  window.OfferStudioAnnouncements = { loadTab };
})();
