(() => {
  const editor = document.getElementById("wordEditor");
  const preview = document.getElementById("wordPreview");
  const previewBanner = document.getElementById("previewBanner");
  const previewCandidateBadge = document.getElementById("previewCandidateBadge");
  const saveIndicator = document.getElementById("saveIndicator");
  const wordCountStat = document.getElementById("wordCountStat");
  const offersList = document.getElementById("offersList");
  const toastEl = document.getElementById("toast");
  const SUSPENSE_LOAD_MS = 2000;

  function waitMs(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  function renderSectionSkeleton(container, variant = "cards", count = 3) {
    if (!container) return;
    if (variant === "kpis") {
      container.innerHTML = Array.from({ length: count })
        .map(
          () => `
          <div class="sk-kpi-card">
            <div class="skeleton-shimmer sk-line sm"></div>
            <div class="skeleton-shimmer sk-line lg"></div>
            <div class="skeleton-shimmer sk-line md"></div>
          </div>`
        )
        .join("");
      return;
    }
    if (variant === "table") {
      container.innerHTML = Array.from({ length: count })
        .map(
          () => `
          <tr>
            <td><div class="skeleton-shimmer sk-table-cell"></div></td>
            <td><div class="skeleton-shimmer sk-table-cell"></div></td>
            <td><div class="skeleton-shimmer sk-pill" style="height:22px;width:72px;"></div></td>
            <td><div class="skeleton-shimmer sk-table-cell"></div></td>
          </tr>`
        )
        .join("");
      return;
    }
    if (variant === "checklist") {
      container.innerHTML = Array.from({ length: count })
        .map(() => `<div class="skeleton-shimmer sk-checklist-item"></div>`)
        .join("");
      return;
    }
    if (variant === "pills") {
      container.innerHTML = Array.from({ length: count })
        .map(() => `<div class="skeleton-shimmer sk-pill"></div>`)
        .join("");
      return;
    }
    if (variant === "preview") {
      container.innerHTML = `
        <div class="skeleton-card-list">
          <div class="skeleton-shimmer sk-line lg"></div>
          <div class="skeleton-shimmer sk-line sm"></div>
          <div class="skeleton-shimmer sk-line"></div>
          <div class="skeleton-shimmer sk-line"></div>
          <div class="skeleton-shimmer sk-line md"></div>
          <div class="skeleton-shimmer sk-box"></div>
        </div>`;
      return;
    }
    container.innerHTML = `<div class="skeleton-card-list">${Array.from({ length: count })
      .map(
        () => `
        <div class="skeleton-list-card">
          <div style="display:flex;justify-content:space-between;gap:8px;align-items:center;">
            <div class="skeleton-shimmer sk-line md"></div>
            <div class="skeleton-shimmer sk-pill" style="height:20px;width:68px;flex-shrink:0;"></div>
          </div>
          <div class="skeleton-shimmer sk-line sm"></div>
          <div class="skeleton-actions-row">
            <div class="skeleton-shimmer sk-chip"></div>
            <div class="skeleton-shimmer sk-chip"></div>
            <div class="skeleton-shimmer sk-chip"></div>
          </div>
        </div>`
      )
      .join("")}</div>`;
  }

  function renderSkeletonList(container, count = 3) {
    renderSectionSkeleton(container, "cards", count);
  }

  async function withSectionSuspense(slots, taskFn, minMs = SUSPENSE_LOAD_MS) {
    const slotList = Array.isArray(slots) ? slots : [{ el: slots, variant: "cards", count: 3 }];
    slotList.forEach((s) => {
      if (s && s.el) renderSectionSkeleton(s.el, s.variant || "cards", s.count || 3);
    });
    const [res] = await Promise.allSettled([Promise.resolve().then(taskFn), waitMs(minMs)]);
    slotList.forEach((s) => {
      if (s && s.el) {
        s.el.classList.remove("lazy-fade-in");
        void s.el.offsetWidth;
        s.el.classList.add("lazy-fade-in");
      }
    });
    if (res.status === "rejected") throw res.reason;
    return res.value;
  }

  async function withSuspense(container, taskFn, minMs = SUSPENSE_LOAD_MS) {
    return withSectionSuspense([{ el: container, variant: "cards", count: 3 }], taskFn, minMs);
  }

  function dismissBootSuspense() {
    const sk = document.getElementById("appSuspenseSkeleton");
    if (!sk) return;
    sk.classList.add("is-leaving");
    setTimeout(() => {
      sk.hidden = true;
    }, 340);
  }

  let activeOfferId = null;
  let activeOfferStatus = "Draft";
  let activeLinkedDocId = "";
  let isPreviewMode = false;
  let savedSelectionRange = null;

  const TEMPLATES = {
    hackerrank: `
      <p style="text-align: left;"><img src="/static/img/hackerrank-logo.png" width="210" alt="HackerRank Logo" style="width: 210px; height: auto;" /></p>
      <p style="color: #475569; font-size: 13px;">184, Old Madras Rd, opp. Vivekananda Metro Station, Binna Mangala, Indiranagar, Bengaluru, Karnataka 560038<br>https://hackerrank.com/</p>
      <hr>
      <p><strong>Date:</strong> {{offer_date}}</p>
      <p><strong>To,</strong><br><strong>{{candidate_name}}</strong></p>
      <p><strong>Subject:</strong> Offer Letter - {{company_name}} {{department}}</p>
      <p>Dear <strong>{{greeting_name}}</strong>,</p>
      <p>We are pleased to inform you that you have been selected as a <strong>{{role_title}}</strong> for the <strong>{{company_name}} {{department}}</strong> at <strong>{{institution}}</strong>.</p>
      <p>As the {{role_title}}, you will lead the {{company_name}} Campus Crew Community at your institution and serve as the primary point of contact between {{company_name}} and your campus.</p>
      <h3>Roles &amp; Responsibilities:</h3>
      <ul>
        <li>Lead and manage the {{company_name}} Campus Crew.</li>
        <li>Organize and execute coding contests, workshops, hackathons, and awareness sessions.</li>
        <li>Drive student participation in {{company_name}} challenges and initiatives.</li>
        <li>Coordinate with the {{company_name}} team to plan and report campus activities.</li>
      </ul>
      <p>You will take ownership of this initiative and work towards building an engaged and skilled developer community at your institution.</p>
      <p>We are confident in your leadership and look forward to your contributions.</p>
      <p>Congratulations and welcome to the {{company_name}} {{department}}.</p>
      <p style="margin-top: 10px;">Best regards,<br><strong>{{hr_name}}</strong><br>{{hr_title}}<br>{{company_name}}</p>
    `,
    completion: `
      <p style="text-align: center; margin-bottom: 16px;"><img src="/static/img/hackerrank-logo.png" width="210" alt="HackerRank Logo" style="width: 210px; height: auto;" /></p>
      <p style="text-align: center; margin: 12px 0 22px; font-size: 16px;"><strong><u>HackerRank Campus Crew Program Completion Letter</u></strong></p>
      <p style="margin: 0 0 12px;"><strong>Date:</strong> {{offer_date}}</p>
      <p style="margin: 0 0 12px;">To Whom It May Concern,</p>
      <p style="margin: 0 0 12px; line-height: 1.55;">This letter certifies that <strong>{{candidate_name}}</strong> successfully completed a six-month term as a <strong>{{role_title}}</strong> in the <strong>{{company_name}} {{department}}</strong> from May to October.</p>
      <p style="margin: 0 0 12px; line-height: 1.55;">During the program, <strong>{{greeting_name}}</strong> supported {{company_name}}'s presence within their campus community by driving student engagement, promoting technical initiatives, and contributing to the growth of the local developer ecosystem.</p>
      <p style="margin: 0 0 12px; line-height: 1.55;">The {{company_name}} {{department}} is a student ambassador program. Participation is voluntary and does not constitute employment, an internship, or any employer-employee relationship with {{company_name}}. Any merchandise or platform access provided during the program were offered as program perks and do not constitute wages or compensation. This letter recognizes successful completion of the program and should not be interpreted as an employment or work experience certificate.</p>
      <p style="margin: 0 0 24px; line-height: 1.55;">We thank <strong>{{greeting_name}}</strong> for their contributions and wish them continued success in their future endeavors.</p>
      <p style="text-align: left; margin: 0 0 4px;"><img src="/static/img/harishankaran-signature.png" width="185" alt="Harishankaran Karunanidhi Signature" style="width: 185px; height: auto;" /></p>
      <p style="text-align: left; margin: 0; line-height: 1.4;"><strong>Harishankaran Karunanidhi</strong><br>CTO &amp; Co-Founder<br>HackerRank</p>
    `,
    standard: `
      <h1 style="text-align: center;">{{company_name}}</h1>
      <p style="text-align: center; color: #64748b;">Official Offer of Employment · {{offer_date}}</p>
      <hr>
      <p>Dear <strong>{{candidate_name}}</strong>,</p>
      <p>We are delighted to offer you the full-time position of <strong>{{role_title}}</strong> in our <strong>{{department}}</strong> department at <strong>{{company_name}}</strong>. Your skills and experience stood out during our interviews, and we are excited to welcome you to the team.</p>
      <h2>1. Position &amp; Compensation Summary</h2>
      <table>
        <thead>
          <tr><th>Term</th><th>Details</th></tr>
        </thead>
        <tbody>
          <tr><td><strong>Role Title</strong></td><td>{{role_title}}</td></tr>
          <tr><td><strong>Department</strong></td><td>{{department}}</td></tr>
          <tr><td><strong>Annual Compensation</strong></td><td>{{salary}}</td></tr>
          <tr><td><strong>Start Date</strong></td><td>{{start_date}}</td></tr>
          <tr><td><strong>Work Location</strong></td><td>{{location}}</td></tr>
        </tbody>
      </table>
      <h2>2. Key Terms &amp; Benefits</h2>
      <ul>
        <li>Comprehensive health, dental, and wellness coverage effective from your joining date.</li>
        <li>Annual performance review and professional learning allowance.</li>
        <li>Paid time off, public holidays, and flexible hybrid collaboration policies.</li>
      </ul>
      <h2>3. Offer Acceptance</h2>
      <p>Please review and confirm your acceptance of this offer on or before <strong>{{expiry_date}}</strong>. Should you have any questions, feel free to reply directly to this email.</p>
      <p style="margin-top: 10px;">Warm regards,<br><strong>{{hr_name}}</strong><br>{{company_name}}</p>
      <hr>
      <p><strong>Candidate Acceptance:</strong> ___________________________ &nbsp;&nbsp; <strong>Date:</strong> _______________</p>
    `,
    internship: `
      <h1 style="text-align: center;">{{company_name}}</h1>
      <p style="text-align: center; color: #64748b;">Internship Offer Letter · {{offer_date}}</p>
      <hr>
      <p>Dear <strong>{{candidate_name}}</strong>,</p>
      <p>Congratulations! <strong>{{company_name}}</strong> is pleased to offer you an internship opportunity as <strong>{{role_title}}</strong> within the <strong>{{department}}</strong> team.</p>
      <h2>Internship Details</h2>
      <ul>
        <li><strong>Start Date:</strong> {{start_date}}</li>
        <li><strong>Stipend / Compensation:</strong> {{salary}}</li>
        <li><strong>Location:</strong> {{location}}</li>
        <li><strong>Mentor / Reporting Lead:</strong> {{hr_name}}</li>
      </ul>
      <p>During this program, you will collaborate on real-world engineering deliverables and receive regular mentorship. Please confirm your acceptance by <strong>{{expiry_date}}</strong>.</p>
      <p style="margin-top: 10px;">Sincerely,<br><strong>{{hr_name}}</strong><br>{{company_name}}</p>
    `,
    executive: `
      <h1>{{company_name}}</h1>
      <p style="color: #475569;">Private &amp; Confidential · Executive Appointment · {{offer_date}}</p>
      <hr>
      <p>Dear <strong>{{candidate_name}}</strong>,</p>
      <p>On behalf of the Leadership Team at <strong>{{company_name}}</strong>, it is my privilege to extend to you an offer to join us as <strong>{{role_title}}</strong>, leading <strong>{{department}}</strong>.</p>
      <h2>Executive Compensation &amp; Terms</h2>
      <table>
        <thead>
          <tr><th>Component</th><th>Provision</th></tr>
        </thead>
        <tbody>
          <tr><td>Base &amp; Total Target Compensation</td><td>{{salary}}</td></tr>
          <tr><td>Commencement Date</td><td>{{start_date}}</td></tr>
          <tr><td>Primary Location</td><td>{{location}}</td></tr>
          <tr><td>Offer Validity</td><td>Valid through {{expiry_date}}</td></tr>
        </tbody>
      </table>
      <p>This offer is subject to standard background verification and execution of our confidentiality agreement. We look forward to building the next chapter together.</p>
      <p style="margin-top: 10px;">With best regards,<br><strong>{{hr_name}}</strong><br>{{company_name}}</p>
    `,
  };

  function showToast(message) {
    toastEl.textContent = message;
    toastEl.hidden = false;
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => {
      toastEl.hidden = true;
    }, 3200);
  }

  function getMergeData() {
    const data = {
      offer_date: new Date().toLocaleDateString("en-US", {
        year: "numeric",
        month: "long",
        day: "numeric",
      }),
    };
    document.querySelectorAll("[data-merge]").forEach((input) => {
      data[input.dataset.merge] = input.value;
    });
    if (activeLinkedDocId) {
      data.__generated_doc_id = activeLinkedDocId;
    }
    return data;
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderMergeHtml(templateHtml, mergeData) {
    return (templateHtml || "").replace(/\{\{\s*([a-zA-Z0-9_]+)\s*\}\}/g, (full, key) => {
      const val = mergeData[key];
      return val && String(val).trim() !== "" ? escapeHtml(val) : full;
    });
  }

  function updateStats() {
    const source = isPreviewMode ? preview : editor;
    const text = (source.innerText || "").trim();
    const words = text ? text.split(/\s+/).length : 0;
    wordCountStat.textContent = `${words} words · ${text.length} characters`;
  }

  function syncPreviewIfActive() {
    if (!isPreviewMode) return;
    const mergeData = getMergeData();
    preview.innerHTML = renderMergeHtml(editor.innerHTML, mergeData);
    previewCandidateBadge.textContent = mergeData.candidate_name || "Candidate";
    updateStats();
  }

  function setMode(previewOn) {
    isPreviewMode = previewOn;
    document.getElementById("btnModeEdit").classList.toggle("active", !previewOn);
    document.getElementById("btnModePreview").classList.toggle("active", previewOn);
    editor.hidden = previewOn;
    preview.hidden = !previewOn;
    previewBanner.hidden = !previewOn;
    document.getElementById("editorRibbon").style.opacity = previewOn ? "0.45" : "1";
    document.getElementById("editorRibbon").style.pointerEvents = previewOn ? "none" : "auto";
    if (previewOn) {
      syncPreviewIfActive();
    } else {
      updateStats();
    }
  }

  try {
    document.execCommand("defaultParagraphSeparator", false, "p");
  } catch (_) {}

  function saveSelection() {
    const sel = window.getSelection();
    if (sel && sel.rangeCount > 0 && editor.contains(sel.anchorNode)) {
      savedSelectionRange = sel.getRangeAt(0).cloneRange();
      syncRibbonFromCursor();
    }
  }

  function restoreSelection() {
    editor.focus();
    if (savedSelectionRange) {
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(savedSelectionRange);
    }
  }

  function getSelectedBlockElements() {
    restoreSelection();
    const sel = window.getSelection();
    const blockTags = new Set(["P", "H1", "H2", "H3", "H4", "LI", "BLOCKQUOTE", "DIV"]);
    const blocks = [];
    const seen = new Set();

    function closestBlock(node) {
      let cur = node && node.nodeType === 3 ? node.parentElement : node;
      while (cur && cur !== editor) {
        if (blockTags.has(cur.tagName)) return cur;
        cur = cur.parentElement;
      }
      return null;
    }

    if (sel && sel.rangeCount > 0 && editor.contains(sel.anchorNode)) {
      const range = sel.getRangeAt(0);
      editor.querySelectorAll("p, h1, h2, h3, h4, li, blockquote").forEach((el) => {
        try {
          if (range.intersectsNode(el) && !seen.has(el)) {
            seen.add(el);
            blocks.push(el);
          }
        } catch (_) {}
      });
      if (!blocks.length) {
        const startBlk = closestBlock(range.startContainer);
        if (startBlk) {
          seen.add(startBlk);
          blocks.push(startBlk);
        }
      }
      if (!blocks.length && range.startContainer && range.startContainer.nodeType === 3 && range.startContainer.parentElement === editor) {
        const p = document.createElement("p");
        const tn = range.startContainer;
        editor.insertBefore(p, tn);
        p.appendChild(tn);
        blocks.push(p);
      }
    }
    return blocks;
  }

  function syncRibbonFromCursor() {
    const lhSel = document.getElementById("lineHeightSelect");
    if (!lhSel) return;
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0 || !editor.contains(sel.anchorNode)) return;
    let cur = sel.anchorNode.nodeType === 3 ? sel.anchorNode.parentElement : sel.anchorNode;
    while (cur && cur !== editor) {
      if (cur.style && cur.style.lineHeight) {
        const val = parseFloat(cur.style.lineHeight);
        if (!Number.isNaN(val)) {
          const match = Array.from(lhSel.options).find((o) => Math.abs(parseFloat(o.value) - val) < 0.05);
          if (match) lhSel.value = match.value;
          return;
        }
      }
      cur = cur.parentElement;
    }
    lhSel.value = "1.5";
  }

  function execCmd(cmd, value = null) {
    restoreSelection();
    document.execCommand(cmd, false, value);
    saveSelection();
    updateStats();
    markUnsaved();
    syncPreviewIfActive();
  }

  function saveMergePrefs() {
    try {
      const m = {};
      document.querySelectorAll("[data-merge]").forEach((inp) => {
        m[inp.dataset.merge] = inp.value;
      });
      localStorage.setItem("offer_studio_merge_v2", JSON.stringify(m));
      localStorage.setItem("offer_studio_prefs_v2", JSON.stringify({
        page_margin: document.getElementById("pageMarginSelect")?.value || "normal",
        active_offer_id: activeOfferId,
        active_offer_status: activeOfferStatus,
      }));
    } catch (_) {}
  }

  function markUnsaved() {
    saveIndicator.textContent = "Unsaved changes";
    localStorage.setItem("offer_studio_draft_v2", editor.innerHTML);
    saveMergePrefs();
  }

  // Restore saved merge fields + page margin prefs cleanly so edits never disappear on reload
  try {
    const savedMerge = JSON.parse(localStorage.getItem("offer_studio_merge_v2") || "null");
    if (savedMerge && typeof savedMerge === "object") {
      document.querySelectorAll("[data-merge]").forEach((inp) => {
        if (savedMerge[inp.dataset.merge] !== undefined) {
          inp.value = savedMerge[inp.dataset.merge];
        }
      });
    }
    const savedPrefs = JSON.parse(localStorage.getItem("offer_studio_prefs_v2") || "null");
    if (savedPrefs && typeof savedPrefs === "object") {
      if (savedPrefs.active_offer_id) activeOfferId = savedPrefs.active_offer_id;
      if (savedPrefs.active_offer_status) activeOfferStatus = savedPrefs.active_offer_status;
      const pm = savedPrefs.page_margin || "normal";
      const pmSel = document.getElementById("pageMarginSelect");
      if (pmSel) pmSel.value = pm;
      [editor, preview].forEach((el) => {
        el.classList.remove("margins-compact", "margins-wide");
        if (pm === "compact") el.classList.add("margins-compact");
        else if (pm === "wide") el.classList.add("margins-wide");
      });
    }
  } catch (_) {}

  // Initialize editor content & normalize accidental multi-blank paragraphs
  const cachedDraft = localStorage.getItem("offer_studio_draft_v2");
  editor.innerHTML = (cachedDraft || TEMPLATES.hackerrank)
    .replace(/(<p>\s*(?:<br\s*\/?>|&nbsp;|\s)*<\/p>\s*){2,}/gi, "<p><br></p>")
    .trim();
  updateStats();

  editor.addEventListener("input", () => {
    markUnsaved();
    updateStats();
    syncPreviewIfActive();
  });
  editor.addEventListener("mouseup", saveSelection);
  editor.addEventListener("keyup", saveSelection);
  editor.addEventListener("blur", () => {
    localStorage.setItem("offer_studio_draft_v2", editor.innerHTML);
    saveMergePrefs();
  });
  window.addEventListener("beforeunload", () => {
    localStorage.setItem("offer_studio_draft_v2", editor.innerHTML);
    saveMergePrefs();
  });
  document.addEventListener("selectionchange", () => {
    const sel = window.getSelection();
    if (sel && sel.rangeCount > 0 && editor.contains(sel.anchorNode)) {
      savedSelectionRange = sel.getRangeAt(0).cloneRange();
    }
  });

  // Mode toggle
  document.getElementById("btnModeEdit").addEventListener("click", () => setMode(false));
  document.getElementById("btnModePreview").addEventListener("click", () => setMode(true));
  document.getElementById("btnBackToEdit").addEventListener("click", () => setMode(false));

  // Ribbon commands
  document.querySelectorAll(".tool-btn[data-cmd]").forEach((btn) => {
    btn.addEventListener("mousedown", (e) => e.preventDefault());
    btn.addEventListener("click", () => execCmd(btn.dataset.cmd));
  });

  document.getElementById("formatBlockSelect").addEventListener("change", (e) => {
    execCmd("formatBlock", e.target.value);
  });

  document.getElementById("fontFamilySelect").addEventListener("change", (e) => {
    execCmd("fontName", e.target.value);
  });

  document.getElementById("fontSizeSelect").addEventListener("change", (e) => {
    execCmd("fontSize", e.target.value);
  });

  // Section-wise Ribbon Tabs, Minimize Toggle & Font Color Swatches
  const editorRibbon = document.getElementById("editorRibbon");
  const btnToggleRibbonMinimize = document.getElementById("btnToggleRibbonMinimize");
  const foreColorPicker = document.getElementById("foreColorPicker");
  const foreColorBar = document.getElementById("foreColorBar");

  function setRibbonSection(secName) {
    editorRibbon.classList.remove("ribbon-minimized");
    btnToggleRibbonMinimize.textContent = "▲";
    localStorage.setItem("offer_studio_ribbon_min", "0");
    document.querySelectorAll("[data-ribbon-sec]").forEach((b) => {
      b.classList.toggle("active", b.dataset.ribbonSec === secName);
    });
    document.querySelectorAll("[data-ribbon-panel]").forEach((p) => {
      p.hidden = p.dataset.ribbonPanel !== secName;
    });
  }

  document.querySelectorAll("[data-ribbon-sec]").forEach((btn) => {
    btn.addEventListener("click", () => setRibbonSection(btn.dataset.ribbonSec));
  });

  function applyRibbonMinimized(isMin) {
    editorRibbon.classList.toggle("ribbon-minimized", isMin);
    btnToggleRibbonMinimize.textContent = isMin ? "▼" : "▲";
    localStorage.setItem("offer_studio_ribbon_min", isMin ? "1" : "0");
  }

  applyRibbonMinimized(localStorage.getItem("offer_studio_ribbon_min") === "1");
  btnToggleRibbonMinimize.addEventListener("click", () => {
    applyRibbonMinimized(!editorRibbon.classList.contains("ribbon-minimized"));
  });

  function applyFontColor(hexColor) {
    foreColorPicker.value = hexColor;
    foreColorBar.style.background = hexColor;
    execCmd("foreColor", hexColor);
  }

  foreColorPicker.addEventListener("input", (e) => {
    applyFontColor(e.target.value);
  });

  document.querySelectorAll("[data-font-color]").forEach((btn) => {
    btn.addEventListener("mousedown", (e) => e.preventDefault());
    btn.addEventListener("click", () => applyFontColor(btn.dataset.fontColor));
  });

  document.getElementById("hiliteColorPicker").addEventListener("input", (e) => {
    execCmd("hiliteColor", e.target.value);
  });

  document.getElementById("btnInsertTable").addEventListener("click", () => {
    const html = `
      <table>
        <thead><tr><th>Component</th><th>Amount / Terms</th></tr></thead>
        <tbody>
          <tr><td>Base Salary</td><td>{{salary}}</td></tr>
          <tr><td>Joining Date</td><td>{{start_date}}</td></tr>
        </tbody>
      </table><p></p>`;
    execCmd("insertHTML", html);
  });

  document.getElementById("btnInsertDivider").addEventListener("click", () => {
    execCmd("insertHorizontalRule");
  });

  document.getElementById("btnInsertSignature").addEventListener("click", () => {
    const html = `
      <p><br></p>
      <p>Sincerely,<br><strong>{{hr_name}}</strong><br>{{hr_title}}<br>{{company_name}}</p>
      <p><strong>Accepted By:</strong> ________________________ &nbsp;&nbsp; <strong>Date:</strong> ______________</p>`;
    execCmd("insertHTML", html);
  });

  // Insert Logo Image into Live Word Editor
  document.getElementById("insertLogoInput").addEventListener("change", (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      if (isPreviewMode) setMode(false);
      execCmd(
        "insertHTML",
        `<p><img src="${reader.result}" width="210" style="width: 210px; height: auto;" alt="Company Logo" /></p>`
      );
      showToast("Logo inserted — click the image anytime to resize or align");
    };
    reader.readAsDataURL(file);
    e.target.value = "";
  });

  // Extra Word Editor tools: Date, Link, Save, Line Spacing, Page Margins, Image Resize Bar
  document.getElementById("btnInsertDate").addEventListener("click", () => {
    execCmd("insertText", formatOrdinalDate(new Date()));
  });

  document.getElementById("btnInsertLink").addEventListener("click", () => {
    const rawUrl = window.prompt("Enter link URL (https://...):", "https://");
    if (!rawUrl || !rawUrl.trim()) return;
    let url = rawUrl.trim();
    if (!/^https?:\/\//i.test(url) && !/^mailto:/i.test(url)) {
      url = `https://${url}`;
    }
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed && editor.contains(sel.anchorNode)) {
      execCmd("createLink", url);
      editor.querySelectorAll(`a[href="${CSS.escape(url)}"]`).forEach((a) => {
        a.style.color = "#2563eb";
        a.style.textDecoration = "underline";
        a.target = "_blank";
        a.rel = "noopener noreferrer";
      });
    } else {
      const safe = escapeHtml(url);
      execCmd(
        "insertHTML",
        `<a href="${safe}" target="_blank" rel="noopener noreferrer" style="color: #2563eb; text-decoration: underline;">${safe}</a>`
      );
    }
    updateStats();
  });

  document.getElementById("btnRibbonSaveWord").addEventListener("click", () => {
    document.getElementById("btnSaveDraft").click();
  });

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
      if (document.activeElement === editor || editor.contains(document.activeElement)) {
        e.preventDefault();
        document.getElementById("btnSaveDraft").click();
      }
    }
  });

  ["formatBlockSelect", "fontFamilySelect", "fontSizeSelect", "lineHeightSelect", "pageMarginSelect"].forEach((selId) => {
    document.getElementById(selId)?.addEventListener("mousedown", saveSelection);
  });

  document.getElementById("lineHeightSelect").addEventListener("change", (e) => {
    const val = e.target.value;
    const blocks = getSelectedBlockElements();
    if (blocks.length) {
      blocks.forEach((blk) => {
        blk.style.lineHeight = val;
      });
      showToast(`Line spacing ${val} applied to selected paragraph`);
    } else {
      showToast("Click inside a line or highlight text first to set its spacing");
    }
    markUnsaved();
    syncPreviewIfActive();
  });

  document.getElementById("pageMarginSelect").addEventListener("change", (e) => {
    const val = e.target.value;
    [editor, preview].forEach((el) => {
      el.classList.remove("margins-compact", "margins-wide");
      if (val === "compact") el.classList.add("margins-compact");
      else if (val === "wide") el.classList.add("margins-wide");
    });
    markUnsaved();
  });

  // Image Size & Alignment Controller
  const imagePropsBar = document.getElementById("imagePropsBar");
  const imgWidthSlider = document.getElementById("imgWidthSlider");
  const imgWidthInput = document.getElementById("imgWidthInput");
  let selectedEditorImg = null;

  function clearSelectedImage() {
    editor.querySelectorAll("img.selected-editor-img").forEach((im) => im.classList.remove("selected-editor-img"));
    selectedEditorImg = null;
    imagePropsBar.hidden = true;
  }

  function applyImageWidth(px) {
    if (!selectedEditorImg) return;
    const clamped = Math.max(40, Math.min(680, Number(px) || 210));
    selectedEditorImg.style.width = `${clamped}px`;
    selectedEditorImg.style.height = "auto";
    selectedEditorImg.setAttribute("width", String(clamped));
    imgWidthSlider.value = String(Math.min(640, Math.max(60, clamped)));
    imgWidthInput.value = String(clamped);
    markUnsaved();
    syncPreviewIfActive();
  }

  editor.addEventListener("click", (e) => {
    const img = e.target.closest("img");
    if (img && editor.contains(img)) {
      editor.querySelectorAll("img.selected-editor-img").forEach((im) => im.classList.remove("selected-editor-img"));
      selectedEditorImg = img;
      img.classList.add("selected-editor-img");
      const curW = Math.round(img.getBoundingClientRect().width || Number(img.getAttribute("width")) || 210);
      imgWidthSlider.value = String(Math.min(640, Math.max(60, curW)));
      imgWidthInput.value = String(curW);
      imagePropsBar.hidden = false;
    } else if (!e.target.closest("#imagePropsBar")) {
      clearSelectedImage();
    }
  });

  imgWidthSlider.addEventListener("input", () => applyImageWidth(imgWidthSlider.value));
  imgWidthInput.addEventListener("input", () => applyImageWidth(imgWidthInput.value));

  document.querySelectorAll("[data-img-preset]").forEach((btn) => {
    btn.addEventListener("click", () => applyImageWidth(btn.dataset.imgPreset));
  });

  document.querySelectorAll("[data-img-align]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!selectedEditorImg) return;
      const align = btn.dataset.imgAlign;
      selectedEditorImg.setAttribute("align", align);
      const wrapper = selectedEditorImg.closest("p, div");
      if (wrapper && editor.contains(wrapper)) {
        wrapper.style.textAlign = align;
      }
      markUnsaved();
      syncPreviewIfActive();
      showToast(`Image aligned ${align}`);
    });
  });

  document.getElementById("btnRemoveImage").addEventListener("click", () => {
    if (!selectedEditorImg) return;
    selectedEditorImg.remove();
    clearSelectedImage();
    markUnsaved();
    updateStats();
    showToast("Image removed");
  });

  document.getElementById("btnCloseImageBar").addEventListener("click", clearSelectedImage);

  document.getElementById("zoomSelect").addEventListener("change", (e) => {
    const scale = e.target.value;
    editor.style.transform = `scale(${scale})`;
    preview.style.transform = `scale(${scale})`;
  });

  // Template switcher
  function applyCandidateTabVisibilityForTemplate(tplKey) {
    const isCompletion = tplKey === "completion";
    const internalTabBtn = document.querySelector('[data-data-tab="internal"]');
    const essentialTabBtn = document.querySelector('[data-data-tab="essential"]');
    const internalPanel = document.querySelector('[data-tab-panel="internal"]');
    const essentialPanel = document.querySelector('[data-tab-panel="essential"]');
    if (internalTabBtn) internalTabBtn.hidden = isCompletion;
    if (isCompletion) {
      if (essentialTabBtn) {
        essentialTabBtn.classList.add("active");
        essentialTabBtn.setAttribute("aria-selected", "true");
      }
      if (internalTabBtn) {
        internalTabBtn.classList.remove("active");
        internalTabBtn.setAttribute("aria-selected", "false");
      }
      if (essentialPanel) essentialPanel.hidden = false;
      if (internalPanel) internalPanel.hidden = true;
    }
  }

  document.querySelectorAll(".tpl-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tpl-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const tplKey = btn.dataset.template;
      editor.innerHTML = TEMPLATES[tplKey].trim();
      applyCandidateTabVisibilityForTemplate(tplKey);
      markUnsaved();
      updateStats();
      syncPreviewIfActive();
      showToast(`Loaded ${btn.textContent} template`);
    });
  });

  // Candidate Data internal tabs (Essential Data vs Internal Details)
  document.querySelectorAll("[data-data-tab]").forEach((tabBtn) => {
    tabBtn.addEventListener("click", () => {
      const targetTab = tabBtn.dataset.dataTab;
      document.querySelectorAll("[data-data-tab]").forEach((btn) => {
        const isActive = btn.dataset.dataTab === targetTab;
        btn.classList.toggle("active", isActive);
        btn.setAttribute("aria-selected", String(isActive));
      });
      document.querySelectorAll("[data-tab-panel]").forEach((panel) => {
        panel.hidden = panel.dataset.tabPanel !== targetTab;
      });
    });
  });

  // Offer Date: auto-detect today's date & support custom calendar/text input
  const offerDateInput = document.getElementById("field_offer_date");
  const offerDatePicker = document.getElementById("offerDatePicker");

  function formatOrdinalDate(dateObj) {
    const day = dateObj.getDate();
    const mod100 = day % 100;
    let suffix = "th";
    if (mod100 < 11 || mod100 > 13) {
      if (day % 10 === 1) suffix = "st";
      else if (day % 10 === 2) suffix = "nd";
      else if (day % 10 === 3) suffix = "rd";
    }
    const month = dateObj.toLocaleDateString("en-US", { month: "long" });
    return `${day}${suffix} ${month}, ${dateObj.getFullYear()}`;
  }

  function toLocalIsoDate(dateObj) {
    const y = dateObj.getFullYear();
    const m = String(dateObj.getMonth() + 1).padStart(2, "0");
    const d = String(dateObj.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
  }

  function setOfferDateToToday() {
    const today = new Date();
    offerDateInput.value = formatOrdinalDate(today);
    offerDatePicker.value = toLocalIsoDate(today);
  }

  setOfferDateToToday();

  offerDatePicker.addEventListener("change", () => {
    if (!offerDatePicker.value) return;
    const [y, m, d] = offerDatePicker.value.split("-").map(Number);
    if (y && m && d) {
      offerDateInput.value = formatOrdinalDate(new Date(y, m - 1, d));
      syncPreviewIfActive();
    }
  });

  document.getElementById("btnTodayOfferDate").addEventListener("click", () => {
    setOfferDateToToday();
    syncPreviewIfActive();
  });

  // Merge fields live input (also persist edits so reload never wipes them)
  document.querySelectorAll("[data-merge]").forEach((input) => {
    input.addEventListener("input", () => {
      saveMergePrefs();
      syncPreviewIfActive();
    });
  });

  // Click chip to insert {{tag}} at cursor
  document.querySelectorAll("#mergeTagButtons .chip").forEach((chip) => {
    chip.addEventListener("mousedown", (e) => e.preventDefault());
    chip.addEventListener("click", () => {
      if (isPreviewMode) setMode(false);
      execCmd("insertText", chip.dataset.tag);
    });
  });

  // Import .DOCX
  document.getElementById("importDocxInput").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const formData = new FormData();
    formData.append("file", file);
    try {
      const res = await fetch("/api/import-docx", { method: "POST", body: formData });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Import failed");
      setMode(false);
      editor.innerHTML = data.html;
      markUnsaved();
      updateStats();
      showToast(`Imported ${data.filename}`);
    } catch (err) {
      showToast(err.message);
    } finally {
      e.target.value = "";
    }
  });

  // Export .PDF
  document.getElementById("btnExportPdf").addEventListener("click", async () => {
    try {
      const mergeData = getMergeData();
      const res = await fetch("/api/export-pdf", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          html: editor.innerHTML,
          merge_data: mergeData,
          apply_merge: true,
          status: activeOfferStatus || "Draft",
          page_margin: document.getElementById("pageMarginSelect")?.value || "normal",
        }),
      });
      if (!res.ok) throw new Error("PDF export failed");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const safeName = (mergeData.candidate_name || "Offer_Letter").replace(/[^a-z0-9_-]+/gi, "_");
      const prefix = document.querySelector(".tpl-btn.active")?.dataset.template === "completion" ? "Completion_Letter" : "Offer_Letter";
      a.href = url;
      a.download = `${prefix}_${safeName}.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast("Downloaded PDF (.pdf) file");
    } catch (err) {
      showToast(err.message);
    }
  });

  // Export .DOCX (Dual Word Engine: Engine 1 OpenXML | Engine 2 docxtpl)
  const wordEngineSelect = document.getElementById("wordEngineSelect");
  const wordTplBox = document.getElementById("wordTplBox");
  const wordTemplateSelect = document.getElementById("wordTemplateSelect");
  const wordEngineHint = document.getElementById("wordEngineHint");
  const uploadWordTplInput = document.getElementById("uploadWordTplInput");
  const btnDeleteWordTemplate = document.getElementById("btnDeleteWordTemplate");
  let wordTemplatesCache = [];

  function syncWordEngineUI() {
    const mode = wordEngineSelect ? wordEngineSelect.value : "openxml";
    if (wordTplBox) wordTplBox.hidden = mode !== "docxtpl";
    if (wordEngineHint && mode === "docxtpl") {
      const slug = wordTemplateSelect?.value || "";
      const found = wordTemplatesCache.find((t) => t.slug === slug);
      if (found) {
        const vars = (found.variables || []).slice(0, 6).map((v) => `{{${v}}}`).join(", ");
        const extra = (found.variables || []).length > 6 ? ` +${found.variables.length - 6} more` : "";
        wordEngineHint.textContent = vars
          ? `docxtpl active · Tags: ${vars}${extra}`
          : `docxtpl active · ${found.filename} (${found.paragraph_count || 0} paras)`;
      } else {
        wordEngineHint.textContent = "Upload any MS Word (.docx) template with {{candidate_name}}, {{role_title}}, etc.";
      }
    }
  }

  async function loadWordTemplates(selectSlug = "") {
    try {
      const res = await fetch("/api/word-templates");
      if (!res.ok) return;
      const data = await res.json();
      wordTemplatesCache = data.templates || [];
      if (wordTemplateSelect) {
        const cur = selectSlug || wordTemplateSelect.value;
        wordTemplateSelect.innerHTML =
          '<option value="">-- Select Uploaded .docx --</option>' +
          wordTemplatesCache
            .map((t) => `<option value="${escapeHtml(t.slug)}">${escapeHtml(t.name)} (${(t.variables || []).length} tags)</option>`)
            .join("");
        if (cur && wordTemplatesCache.some((t) => t.slug === cur)) {
          wordTemplateSelect.value = cur;
        } else if (!wordTemplateSelect.value && wordTemplatesCache.length) {
          wordTemplateSelect.value = wordTemplatesCache[0].slug;
        }
      }
      syncWordEngineUI();
    } catch (_) {}
  }

  wordEngineSelect?.addEventListener("change", () => {
    syncWordEngineUI();
    if (wordEngineSelect.value === "docxtpl" && !wordTemplatesCache.length) {
      loadWordTemplates();
    }
  });
  wordTemplateSelect?.addEventListener("change", syncWordEngineUI);

  uploadWordTplInput?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    try {
      const res = await fetch("/api/word-templates", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Upload failed");
      if (wordEngineSelect) wordEngineSelect.value = "docxtpl";
      await loadWordTemplates(data.template.slug);
      showToast(`Uploaded "${data.template.name}" (${(data.template.variables || []).length} tags)`);
    } catch (err) {
      showToast(err.message);
    } finally {
      e.target.value = "";
    }
  });

  btnDeleteWordTemplate?.addEventListener("click", async () => {
    const slug = wordTemplateSelect?.value;
    if (!slug) return;
    if (!window.confirm("Delete this uploaded .docx Word template?")) return;
    const res = await fetch(`/api/word-templates/${encodeURIComponent(slug)}`, { method: "DELETE" });
    if (res.ok) {
      await loadWordTemplates("");
      showToast("Word template deleted");
    }
  });

  loadWordTemplates();

  // Sidebar Section 2: Saved SuperDoc Word Files (+ upload, Open Saved Docs, Load & Send)
  const sidebarDocsList = document.getElementById("sidebarDocsList");
  const sidebarQuickDocxInput = document.getElementById("sidebarQuickDocxInput");
  const sidebarActiveDocBadge = document.getElementById("sidebarActiveDocBadge");
  const sidebarActiveDocLabel = document.getElementById("sidebarActiveDocLabel");
  const btnClearActiveDoc = document.getElementById("btnClearActiveDoc");
  let sidebarDocsCache = [];

  function syncActiveDocBadge() {
    if (!sidebarActiveDocBadge || !sidebarActiveDocLabel) return;
    const found = sidebarDocsCache.find((d) => d.id === activeLinkedDocId);
    if (activeLinkedDocId && found) {
      sidebarActiveDocBadge.hidden = false;
      sidebarActiveDocLabel.textContent = `Linked: ${found.title} (v${found.current_version})`;
    } else if (activeLinkedDocId) {
      sidebarActiveDocBadge.hidden = false;
      sidebarActiveDocLabel.textContent = `Linked: ${activeLinkedDocId}`;
    } else {
      sidebarActiveDocBadge.hidden = true;
      sidebarActiveDocLabel.textContent = "";
    }
  }

  function renderSidebarDocsList() {
    if (!sidebarDocsList) return;
    if (!sidebarDocsCache.length) {
      sidebarDocsList.innerHTML = '<div style="font-size:11.5px;color:var(--text-muted);padding:4px 2px;">No saved Docs yet. Click <strong>+</strong> to upload a .docx file.</div>';
      return;
    }
    sidebarDocsList.innerHTML = "";
    sidebarDocsCache.slice(0, 12).forEach((d) => {
      const isAct = activeLinkedDocId === d.id;
      const card = document.createElement("div");
      card.style.cssText = isAct
        ? "border:1px solid #00ea64;background:rgba(0,234,100,0.12);border-radius:8px;padding:7px 9px;display:flex;flex-direction:column;gap:4px;"
        : "border:1px solid var(--border);background:rgba(15,23,42,0.28);border-radius:8px;padding:7px 9px;display:flex;flex-direction:column;gap:4px;";
      card.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
          <strong style="font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(d.title)}</strong>
          <span style="font-size:10px;color:#86efac;flex-shrink:0;">v${d.current_version}</span>
        </div>
        <div style="display:flex;gap:4px;align-items:center;flex-wrap:wrap;">
          <button type="button" class="btn btn-primary btn-sm js-sb-load-doc" style="padding:2px 7px;font-size:11px;">Load</button>
          <button type="button" class="btn btn-secondary btn-sm js-sb-merge-doc" style="padding:2px 7px;font-size:11px;" title="Merge Candidate Data tags ({{candidate_name}}, etc.) into this .docx via docxtpl">Merge</button>
          <a href="/docs/${encodeURIComponent(d.id)}/edit" class="btn btn-secondary btn-sm" style="padding:2px 7px;font-size:11px;text-decoration:none;">Edit</a>
          <a href="/api/docs/${encodeURIComponent(d.id)}/download" class="btn btn-ghost btn-sm" style="padding:2px 6px;font-size:11px;text-decoration:none;">.docx</a>
        </div>
      `;
      card.querySelector(".js-sb-load-doc").addEventListener("click", async () => {
        try {
          const res = await fetch(`/api/docs/${encodeURIComponent(d.id)}/preview-html`);
          const data = await res.json();
          if (!res.ok) throw new Error(data.error || "Could not load document");
          setMode(false);
          editor.innerHTML = data.html || "<p></p>";
          activeLinkedDocId = d.id;
          syncActiveDocBadge();
          renderSidebarDocsList();
          markUnsaved();
          updateStats();
          syncPreviewIfActive();
          showToast(`Loaded "${d.title}" (v${d.current_version}) — ready to Send`);
        } catch (err) {
          showToast(err.message);
        }
      });
      card.querySelector(".js-sb-merge-doc").addEventListener("click", async () => {
        try {
          const mergeData = getMergeData();
          const res = await fetch(`/api/docs/${encodeURIComponent(d.id)}/generate`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              merge_data: mergeData,
              offer_id: activeOfferId || null,
            }),
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data.error || "Merge failed");
          const genDoc = data.doc;
          activeLinkedDocId = genDoc.id;
          const prevRes = await fetch(`/api/docs/${encodeURIComponent(genDoc.id)}/preview-html`);
          if (prevRes.ok) {
            const prevData = await prevRes.json();
            setMode(false);
            editor.innerHTML = prevData.html || editor.innerHTML;
          }
          await loadSidebarDocs();
          markUnsaved();
          updateStats();
          syncPreviewIfActive();
          showToast(`Merged "${d.title}" for ${mergeData.candidate_name || "Candidate"} — ready to Send`);
        } catch (err) {
          showToast(err.message);
        }
      });
      sidebarDocsList.appendChild(card);
    });
  }

  const btnExpandDocsSection = document.getElementById("btnExpandDocsSection");
  let docsExpanded = localStorage.getItem("offer_studio_docs_expanded") === "1";
  function syncDocsExpanded() {
    if (!sidebarDocsList || !btnExpandDocsSection) return;
    sidebarDocsList.style.maxHeight = docsExpanded ? "480px" : "185px";
    btnExpandDocsSection.textContent = docsExpanded ? "Compact" : "Expand";
  }
  btnExpandDocsSection?.addEventListener("click", () => {
    docsExpanded = !docsExpanded;
    localStorage.setItem("offer_studio_docs_expanded", docsExpanded ? "1" : "0");
    syncDocsExpanded();
  });
  syncDocsExpanded();

  async function loadSidebarDocs() {
    if (!sidebarDocsList) return;
    try {
      const res = await fetch("/api/docs");
      if (!res.ok) return;
      const data = await res.json();
      sidebarDocsCache = data.docs || [];
      syncActiveDocBadge();
      renderSidebarDocsList();
    } catch (_) {}
  }

  sidebarQuickDocxInput?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    try {
      const res = await fetch("/api/docs/upload", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Upload failed");
      showToast(`Added "${data.doc.title}" to Docs Word Files`);
      await loadSidebarDocs();
    } catch (err) {
      showToast(err.message);
    }
  });

  btnClearActiveDoc?.addEventListener("click", () => {
    activeLinkedDocId = "";
    syncActiveDocBadge();
    renderSidebarDocsList();
    markUnsaved();
    showToast("Detached linked SuperDoc file");
  });

  loadSidebarDocs();

  document.getElementById("btnExportDocx").addEventListener("click", async () => {
    try {
      const mergeData = getMergeData();
      const engine = wordEngineSelect ? wordEngineSelect.value : "openxml";
      const wordTplSlug = wordTemplateSelect ? wordTemplateSelect.value : "";
      if (engine === "docxtpl" && !wordTplSlug) {
        showToast("Select or upload a .docx template first for docxtpl engine.");
        return;
      }
      const res = await fetch("/api/export-docx", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          engine,
          word_template_slug: wordTplSlug,
          page_margin: document.getElementById("pageMarginSelect")?.value || "normal",
          html: editor.innerHTML,
          merge_data: mergeData,
          apply_merge: true,
        }),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.error || "Export failed");
      }
      const usedEngine = res.headers.get("X-Word-Engine") || engine;
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const safeName = (mergeData.candidate_name || "Offer_Letter").replace(/[^a-z0-9_-]+/gi, "_");
      const prefix = document.querySelector(".tpl-btn.active")?.dataset.template === "completion" ? "Completion_Letter" : "Offer_Letter";
      a.href = url;
      a.download = `${prefix}_${safeName}.docx`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast(`Downloaded Word (.docx) via ${usedEngine === "docxtpl" ? "docxtpl Engine" : "OpenXML Engine"}`);
    } catch (err) {
      showToast(err.message);
    }
  });

  // Print / PDF
  document.getElementById("btnPrintPdf").addEventListener("click", () => {
    const wasEdit = !isPreviewMode;
    if (wasEdit) setMode(true);
    setTimeout(() => {
      window.print();
      if (wasEdit) setMode(false);
    }, 100);
  });

  // Save Draft (single active edition — updates in-place instead of creating duplicates)
  let isSavingDraft = false;
  document.getElementById("btnSaveDraft").addEventListener("click", async () => {
    if (isSavingDraft) return;
    isSavingDraft = true;
    const btn = document.getElementById("btnSaveDraft");
    const ribbonBtn = document.getElementById("btnRibbonSaveWord");
    if (btn) btn.disabled = true;
    if (ribbonBtn) ribbonBtn.disabled = true;
    const mergeData = getMergeData();
    try {
      const res = await fetch("/api/offers", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          id: activeOfferId,
          template_html: editor.innerHTML,
          merge_data: mergeData,
          subject: document.getElementById("send_subject").value,
          status: "Draft",
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Could not save draft");
      activeOfferId = data.offer.id;
      activeOfferStatus = data.offer.status || "Draft";
      saveMergePrefs();
      saveIndicator.textContent = "Saved (Single Edition)";
      showToast("Draft updated cleanly");
      loadOffers();
      if (window.OfferStudio && window.OfferStudio.onStateChanged) window.OfferStudio.onStateChanged();
    } catch (err) {
      showToast(err.message);
    } finally {
      isSavingDraft = false;
      if (btn) btn.disabled = false;
      if (ribbonBtn) ribbonBtn.disabled = false;
    }
  });

  // Modal helpers
  function openModal(id) {
    document.getElementById(id).hidden = false;
  }
  function closeModal(id) {
    document.getElementById(id).hidden = true;
  }
  document.querySelectorAll("[data-close]").forEach((btn) => {
    btn.addEventListener("click", () => closeModal(btn.dataset.close));
  });

  // Separate 3-Provider SMTP Manager (Google Default, Microsoft 365, Zoho/Custom)
  const SMTP_STORAGE_KEY = "offer_studio_smtp_profiles_v2";
  const SMTP_DEFAULTS = {
    google: {
      provider: "google",
      label: "Google / Gmail (Default)",
      host: "smtp.gmail.com",
      port: "587",
      security: "tls",
      from_name: "HR & Talent Team",
      username: "",
      from_email: "",
      password: "",
    },
    microsoft: {
      provider: "microsoft",
      label: "Microsoft 365 / Outlook",
      host: "smtp.office365.com",
      port: "587",
      security: "tls",
      from_name: "HR & Talent Team",
      username: "",
      from_email: "",
      password: "",
    },
    custom: {
      provider: "custom",
      label: "Zoho / Custom SMTP",
      host: "smtp.zoho.com",
      port: "465",
      security: "ssl",
      from_name: "HR & Talent Team",
      username: "",
      from_email: "",
      password: "",
    },
  };

  let smtpStore = {
    activeProvider: "google",
    editingProvider: "google",
    envGoogle: { host: "smtp.gmail.com", port: "587", security: "tls", from_name: "HR & Talent Team", username: "", from_email: "", has_env_password: false },
    profiles: {
      google: { ...SMTP_DEFAULTS.google },
      microsoft: { ...SMTP_DEFAULTS.microsoft },
      custom: { ...SMTP_DEFAULTS.custom },
    },
  };

  try {
    const rawSaved = JSON.parse(localStorage.getItem(SMTP_STORAGE_KEY) || "null");
    if (rawSaved && rawSaved.profiles) {
      smtpStore.activeProvider = rawSaved.activeProvider || "google";
      ["google", "microsoft", "custom"].forEach((p) => {
        if (rawSaved.profiles[p]) {
          smtpStore.profiles[p] = { ...SMTP_DEFAULTS[p], ...rawSaved.profiles[p], provider: p };
        }
      });
    }
  } catch (_) {
    // Ignore corrupt localStorage
  }

  function saveSmtpStoreLocal() {
    localStorage.setItem(
      SMTP_STORAGE_KEY,
      JSON.stringify({
        activeProvider: smtpStore.activeProvider,
        profiles: smtpStore.profiles,
      })
    );
  }

  function readCurrentSmtpFormFields(providerKey) {
    return {
      provider: providerKey,
      host: document.getElementById("smtp_host").value.trim(),
      port: document.getElementById("smtp_port").value.trim(),
      security: document.getElementById("smtp_security").value,
      from_name: document.getElementById("smtp_from_name").value.trim(),
      username: document.getElementById("smtp_username").value.trim(),
      from_email: document.getElementById("smtp_from_email").value.trim(),
      password: document.getElementById("smtp_password").value,
    };
  }

  function renderSmtpProviderForm(providerKey) {
    smtpStore.editingProvider = providerKey;
    const p = smtpStore.profiles[providerKey] || SMTP_DEFAULTS[providerKey];

    document.querySelectorAll("[data-smtp-tab]").forEach((btn) => {
      const active = btn.dataset.smtpTab === providerKey;
      btn.classList.toggle("active", active);
    });

    document.getElementById("msSmtpHint").hidden = providerKey !== "microsoft";
    document.getElementById("smtp_host").value = p.host || SMTP_DEFAULTS[providerKey].host;
    document.getElementById("smtp_port").value = p.port || SMTP_DEFAULTS[providerKey].port;
    document.getElementById("smtp_security").value = p.security || SMTP_DEFAULTS[providerKey].security;
    document.getElementById("smtp_from_name").value = p.from_name || "HR & Talent Team";
    document.getElementById("smtp_username").value = p.username || "";
    document.getElementById("smtp_from_email").value = p.from_email || "";
    document.getElementById("smtp_password").value = p.password || "";

    const isGoogle = providerKey === "google";
    document.getElementById("envPwdBadge").textContent =
      isGoogle && smtpStore.envGoogle.has_env_password && !p.password ? "(saved in .env)" : "";
    updateActiveSmtpBadges();
  }

  function updateActiveSmtpBadges() {
    const activeKey = smtpStore.activeProvider || "google";
    const activeProfile = smtpStore.profiles[activeKey] || SMTP_DEFAULTS.google;
    const shortProvider = activeKey === "google" ? "Google" : activeKey === "microsoft" ? "Microsoft" : "Custom SMTP";
    const userEmail = activeProfile.username || (activeKey === "google" ? smtpStore.envGoogle.username : "") || "configured in .env";
    const summary = `${userEmail} (${shortProvider})`;

    const noteEl = document.getElementById("smtpActiveProviderNote");
    if (noteEl) {
      noteEl.innerHTML = `<strong>Active Sender:</strong> <span>${escapeHtml(summary)}</span>`;
    }
    const sendBadge = document.getElementById("sendActiveSmtpBadge");
    if (sendBadge) sendBadge.textContent = `From: ${summary}`;
    const bulkBadge = document.getElementById("bulkActiveSmtpBadge");
    if (bulkBadge) bulkBadge.textContent = `From: ${summary}`;

    const hasCreds = Boolean(
      activeProfile.username && (activeProfile.password || (activeKey === "google" && smtpStore.envGoogle.has_env_password))
    ) || Boolean(activeKey === "google" && smtpStore.envGoogle.username && smtpStore.envGoogle.has_env_password);
    document.getElementById("smtpStatusDot").classList.toggle("ok", hasCreds);
  }

  function collectSmtpForm(useModalEditingProvider = false) {
    const key = useModalEditingProvider ? smtpStore.editingProvider : smtpStore.activeProvider;
    const profile =
      useModalEditingProvider && !document.getElementById("smtpModal").hidden
        ? readCurrentSmtpFormFields(key)
        : smtpStore.profiles[key] || SMTP_DEFAULTS.google;
    return {
      provider: key,
      host: profile.host,
      port: profile.port,
      security: profile.security,
      from_name: profile.from_name,
      username: profile.username,
      from_email: profile.from_email,
      password: profile.password,
    };
  }

  async function loadSmtpConfig() {
    try {
      const res = await fetch("/api/smtp-config");
      const cfg = await res.json();
      smtpStore.envGoogle = {
        host: cfg.host || "smtp.gmail.com",
        port: cfg.port || "587",
        security: cfg.security || "tls",
        from_name: cfg.from_name || "HR & Talent Team",
        username: cfg.username || "",
        from_email: cfg.from_email || "",
        has_env_password: Boolean(cfg.has_env_password),
      };
      // Populate Google profile from .env defaults if empty
      const g = smtpStore.profiles.google;
      if (!g.username && cfg.username) g.username = cfg.username;
      if (!g.from_email && cfg.from_email) g.from_email = cfg.from_email;
      if (!g.from_name && cfg.from_name) g.from_name = cfg.from_name;
      if (!g.host && cfg.host) g.host = cfg.host;
      if (!g.port && cfg.port) g.port = cfg.port;
      renderSmtpProviderForm(smtpStore.activeProvider || "google");
    } catch (_) {
      // Ignore startup error
    }
  }

  document.getElementById("btnSmtpModal").addEventListener("click", () => {
    document.getElementById("smtpFeedback").hidden = true;
    renderSmtpProviderForm(smtpStore.activeProvider || "google");
    openModal("smtpModal");
  });

  document.querySelectorAll("[data-smtp-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      // Persist edits made in the previous tab to its own profile before switching
      const prevKey = smtpStore.editingProvider;
      smtpStore.profiles[prevKey] = {
        ...smtpStore.profiles[prevKey],
        ...readCurrentSmtpFormFields(prevKey),
      };
      saveSmtpStoreLocal();
      document.getElementById("smtpFeedback").hidden = true;
      renderSmtpProviderForm(btn.dataset.smtpTab);
    });
  });

  document.getElementById("btnUseDefaultGoogle").addEventListener("click", () => {
    smtpStore.activeProvider = "google";
    smtpStore.profiles.google = {
      ...SMTP_DEFAULTS.google,
      ...smtpStore.envGoogle,
      password: smtpStore.profiles.google.password || "",
      provider: "google",
    };
    saveSmtpStoreLocal();
    renderSmtpProviderForm("google");
    document.getElementById("smtpFeedback").hidden = false;
    document.getElementById("smtpFeedback").className = "feedback-box ok";
    document.getElementById("smtpFeedback").textContent = "Switched active sender back to Google / Gmail (Default).";
  });

  document.getElementById("btnTestSmtp").addEventListener("click", async () => {
    const key = smtpStore.editingProvider;
    const currentFields = readCurrentSmtpFormFields(key);
    smtpStore.profiles[key] = { ...smtpStore.profiles[key], ...currentFields };
    saveSmtpStoreLocal();

    const fb = document.getElementById("smtpFeedback");
    fb.hidden = false;
    fb.className = "feedback-box";
    fb.textContent = `Testing ${SMTP_DEFAULTS[key].label} connection...`;
    try {
      const res = await fetch("/api/smtp-test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(collectSmtpForm(true)),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Connection failed");
      fb.className = "feedback-box ok";
      fb.textContent = data.message;
      document.getElementById("smtpStatusDot").classList.add("ok");
    } catch (err) {
      fb.className = "feedback-box error";
      fb.textContent = err.message;
    }
  });

  document.getElementById("smtpForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const key = smtpStore.editingProvider;
    const fields = readCurrentSmtpFormFields(key);
    smtpStore.profiles[key] = { ...smtpStore.profiles[key], ...fields };
    smtpStore.activeProvider = key;
    saveSmtpStoreLocal();
    updateActiveSmtpBadges();

    const fb = document.getElementById("smtpFeedback");
    try {
      const res = await fetch("/api/smtp-config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(fields),
      });
      const data = await res.json();
      if (!res.ok) throw new Error("Could not save settings");
      fb.hidden = false;
      fb.className = "feedback-box ok";
      fb.textContent = `Saved ${SMTP_DEFAULTS[key].label} and set as active sender!`;
      updateActiveSmtpBadges();
    } catch (err) {
      fb.hidden = false;
      fb.className = "feedback-box error";
      fb.textContent = err.message;
    }
  });

  function buildVerificationReceiptHtml(v) {
    if (!v || !v.to_email) return "Mail sent.";
    return `Mail sent to <strong>${escapeHtml(v.to_email)}</strong>`;
  }

  // Send Offer Modal (Text-based email + PDF attachment + Optional Confirmation Link)
  const DEFAULT_EMAIL_BODY = [
    "Dear {{greeting_name}},",
    "",
    "Congratulations! We are pleased to share your official Offer Letter for the {{role_title}} position with {{company_name}} ({{department}}).",
    "",
    "Please find your official offer letter attached to this email as a PDF document.",
    "",
    "If you have any questions, feel free to reply directly to this email.",
    "",
    "Best regards,",
    "{{hr_name}}",
    "{{hr_title}}",
    "{{company_name}}",
  ].join("\n");

  const emailBodyInput = document.getElementById("send_email_body");
  const emailPreviewEl = document.getElementById("emailTextPreview");
  const btnPreviewEmailText = document.getElementById("btnPreviewEmailText");
  const sendIncludeConfLink = document.getElementById("send_include_confirmation_link");
  const sendBccSelf = document.getElementById("send_bcc_self");
  let isEmailTextPreview = false;

  if (emailBodyInput && !emailBodyInput.value.trim()) {
    emailBodyInput.value = DEFAULT_EMAIL_BODY;
  }

  function renderPlainMerge(templateText, mergeData) {
    return (templateText || "").replace(/\{\{\s*([a-zA-Z0-9_]+)\s*\}\}/g, (match, key) => {
      const val = mergeData[key];
      return val && String(val).trim() ? String(val) : match;
    });
  }

  function buildEmailPreviewText(rawTemplate, mergeData, includeLink, includeLetter, portalSampleUrl) {
    let txt = renderPlainMerge(rawTemplate, {
      ...mergeData,
      portal_url: includeLink ? portalSampleUrl : "",
    });
    if (!includeLink) {
      txt = txt.replace(/\n*[^\n]*\{\{\s*portal_url\s*\}\}[^\n]*/g, "").trim();
    } else if (!txt.includes(portalSampleUrl)) {
      txt = `${txt.trimEnd()}\n\nOfficial Confirmation Link (Review & Accept):\n${portalSampleUrl}`;
    }
    if (includeLetter) {
      const tempDiv = document.createElement("div");
      tempDiv.innerHTML = renderMergeHtml(editor.innerHTML, mergeData);
      const plainLetter = (tempDiv.innerText || "").trim();
      if (plainLetter) {
        txt += `\n\n${"-".repeat(48)}\n${plainLetter}`;
      }
    }
    return txt;
  }

  function setEmailPreviewMode(showPreview) {
    isEmailTextPreview = showPreview;
    if (showPreview) {
      const mergeData = getMergeData();
      const sampleUrl = `${window.location.origin}/offer/<unique-token>`;
      emailPreviewEl.textContent = buildEmailPreviewText(
        emailBodyInput.value,
        mergeData,
        sendIncludeConfLink.checked,
        document.getElementById("send_include_letter_text").checked,
        sampleUrl
      );
      emailPreviewEl.hidden = false;
      emailBodyInput.hidden = true;
      btnPreviewEmailText.textContent = "Edit Message";
    } else {
      emailPreviewEl.hidden = true;
      emailBodyInput.hidden = false;
      btnPreviewEmailText.textContent = "Preview Message";
    }
  }

  btnPreviewEmailText.addEventListener("click", () => {
    setEmailPreviewMode(!isEmailTextPreview);
  });

  [sendIncludeConfLink, document.getElementById("send_include_letter_text")].forEach((el) => {
    el.addEventListener("change", () => {
      if (isEmailTextPreview) setEmailPreviewMode(true);
    });
  });

  const COMPLETION_EMAIL_SUBJECT = "Completion Letter - {{company_name}} {{department}}";
  const COMPLETION_EMAIL_BODY = [
    "Dear {{greeting_name}},",
    "",
    "Congratulations on successfully completing your six-month term as a {{role_title}} in the {{company_name}} {{department}}!",
    "",
    "Thank you for your dedication, leadership, and meaningful contributions toward driving student engagement, promoting technical initiatives, and growing the developer community at {{institution}}.",
    "",
    "Please find your official Program Completion Letter attached to this email as a PDF document.",
    "",
    "We wish you continued success in all your future endeavors!",
    "",
    "Warm regards,",
  ].join("\n");

  const BUILTIN_OFFER_EMAIL_PRESETS = [
    {
      slug: "__builtin_offer",
      name: "Offer Letter (Default)",
      subject: "Offer Letter - {{company_name}} {{department}}",
      body: DEFAULT_EMAIL_BODY,
      cc: "",
      cc_campus_crew: false,
      builtin: true,
    },
    {
      slug: "__builtin_completion",
      name: "Completion Letter (Sanskruti & Hari Sir)",
      subject: COMPLETION_EMAIL_SUBJECT,
      body: COMPLETION_EMAIL_BODY,
      cc: "",
      cc_campus_crew: false,
      builtin: true,
    },
  ];

  let cachedOfferEmailTemplates = [...BUILTIN_OFFER_EMAIL_PRESETS];

  async function refreshOfferEmailTemplates(selectSlug = "") {
    try {
      const res = await fetch("/api/email-templates?scope=offer");
      const data = res.ok ? await res.json() : { templates: [] };
      const savedList = data.templates || [];
      cachedOfferEmailTemplates = [...BUILTIN_OFFER_EMAIL_PRESETS, ...savedList];
      [
        { selId: "sendSavedEmailSelect", placeholder: "-- Select Email Template --" },
        { selId: "bulkSavedEmailSelect", placeholder: "-- Select Email Template --" },
      ].forEach(({ selId, placeholder }) => {
        const sel = document.getElementById(selId);
        if (!sel) return;
        const prev = selectSlug || sel.value;
        sel.innerHTML = `<option value="">${placeholder}</option>` +
          cachedOfferEmailTemplates.map((t) => `<option value="${escapeHtml(t.slug)}">${escapeHtml(t.name)}</option>`).join("");
        if (prev && cachedOfferEmailTemplates.some((t) => t.slug === prev)) sel.value = prev;
      });
    } catch (_) {}
  }

  function syncSendPdfFilename() {
    const subj = (document.getElementById("send_subject")?.value || "").toLowerCase();
    const isComp = subj.includes("completion letter") || document.querySelector(".tpl-btn.active")?.dataset.template === "completion";
    const safeName = (getMergeData().candidate_name || "Candidate").replace(/[^a-z0-9_-]+/gi, "_");
    const el = document.getElementById("sendPdfFilename");
    if (el) el.textContent = `${isComp ? "Completion_Letter" : "Offer_Letter"}_${safeName}.pdf`;
  }

  function applySavedOfferEmailTemplate(slug, targetMode) {
    const tpl = cachedOfferEmailTemplates.find((t) => t.slug === slug);
    if (!tpl) return;
    if (targetMode === "send") {
      document.getElementById("send_subject").value = tpl.subject || "";
      emailBodyInput.value = tpl.body || "";
      document.getElementById("send_cc_email").value = tpl.cc || "";
      const crewChk = document.getElementById("send_cc_campus_crew");
      if (crewChk) crewChk.checked = Boolean(tpl.cc_campus_crew);
      syncSendPdfFilename();
      if (isEmailTextPreview) setEmailPreviewMode(true);
    } else {
      bulkSubjectInput.value = tpl.subject || "";
      bulkEmailBodyInput.value = tpl.body || "";
      bulkCcInput.value = tpl.cc || "";
      const crewChk = document.getElementById("bulk_cc_campus_crew");
      if (crewChk) crewChk.checked = Boolean(tpl.cc_campus_crew);
      renderBulkCandidatePreview();
    }
    showToast(`Loaded Email Template: ${tpl.name}`);
  }

  async function saveCurrentOfferEmailTemplate(sourceMode) {
    const defaultName = (sourceMode === "send"
      ? document.getElementById("sendSavedEmailSelect")?.selectedOptions?.[0]?.textContent
      : document.getElementById("bulkSavedEmailSelect")?.selectedOptions?.[0]?.textContent) || "";
    const suggested = defaultName.startsWith("--") ? "" : defaultName;
    const name = window.prompt("Enter a Name to save this Email Template:", suggested);
    if (!name || !name.trim()) return;
    const payload = sourceMode === "send"
      ? {
          name: name.trim(),
          scope: "offer",
          subject: document.getElementById("send_subject").value,
          body: emailBodyInput.value,
          cc: document.getElementById("send_cc_email").value.trim(),
          cc_campus_crew: Boolean(document.getElementById("send_cc_campus_crew")?.checked),
        }
      : {
          name: name.trim(),
          scope: "offer",
          subject: bulkSubjectInput.value,
          body: bulkEmailBodyInput.value,
          cc: bulkCcInput.value.trim(),
          cc_campus_crew: Boolean(document.getElementById("bulk_cc_campus_crew")?.checked),
        };
    const res = await fetch("/api/email-templates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.error || "Could not save email template");
      return;
    }
    await refreshOfferEmailTemplates(data.template?.slug || "");
    showToast(`Saved Email Template "${name.trim()}"`);
  }

  async function deleteSelectedOfferEmailTemplate(selId) {
    const slug = document.getElementById(selId)?.value;
    if (!slug) {
      showToast("Select a saved template first.");
      return;
    }
    const res = await fetch(`/api/email-templates/${encodeURIComponent(slug)}`, { method: "DELETE" });
    if (res.ok) {
      await refreshOfferEmailTemplates("");
      showToast("Saved email template deleted");
    }
  }

  document.getElementById("send_subject")?.addEventListener("input", syncSendPdfFilename);
  document.getElementById("sendSavedEmailSelect")?.addEventListener("change", (e) => {
    if (e.target.value) applySavedOfferEmailTemplate(e.target.value, "send");
  });
  document.getElementById("bulkSavedEmailSelect")?.addEventListener("change", (e) => {
    if (e.target.value) applySavedOfferEmailTemplate(e.target.value, "bulk");
  });
  document.getElementById("btnSaveOfferEmailTpl")?.addEventListener("click", () => saveCurrentOfferEmailTemplate("send"));
  document.getElementById("btnSaveEmailBodyShortcut")?.addEventListener("click", () => saveCurrentOfferEmailTemplate("send"));
  document.getElementById("btnSaveBulkEmailTpl")?.addEventListener("click", () => saveCurrentOfferEmailTemplate("bulk"));
  document.getElementById("btnDeleteOfferEmailTpl")?.addEventListener("click", () => deleteSelectedOfferEmailTemplate("sendSavedEmailSelect"));
  document.getElementById("btnDeleteBulkEmailTpl")?.addEventListener("click", () => deleteSelectedOfferEmailTemplate("bulkSavedEmailSelect"));

  document.getElementById("btnResetEmailBody").addEventListener("click", () => {
    emailBodyInput.value = DEFAULT_EMAIL_BODY;
    if (isEmailTextPreview) {
      setEmailPreviewMode(true);
    }
  });

  document.getElementById("emailMergeChips").addEventListener("click", (e) => {
    const chip = e.target.closest("[data-email-tag]");
    if (!chip) return;
    if (isEmailTextPreview) setEmailPreviewMode(false);
    const tag = chip.getAttribute("data-email-tag");
    const start = emailBodyInput.selectionStart ?? emailBodyInput.value.length;
    const end = emailBodyInput.selectionEnd ?? emailBodyInput.value.length;
    const before = emailBodyInput.value.slice(0, start);
    const after = emailBodyInput.value.slice(end);
    emailBodyInput.value = before + tag + after;
    emailBodyInput.focus();
    const nextPos = start + tag.length;
    emailBodyInput.setSelectionRange(nextPos, nextPos);
  });

  document.getElementById("btnOpenSendModal").addEventListener("click", () => {
    const mergeData = getMergeData();
    document.getElementById("send_to_email").value = mergeData.candidate_email || "";
    const safeName = (mergeData.candidate_name || "Candidate")
      .trim()
      .replace(/[^a-zA-Z0-9_-]+/g, "_")
      .replace(/^_+|_+$/g, "") || "Candidate";
    syncSendPdfFilename();
    document.getElementById("sendFeedback").hidden = true;
    updateActiveSmtpBadges();
    setEmailPreviewMode(false);
    refreshOfferEmailTemplates();
    openModal("sendModal");
  });

  document.getElementById("sendOfferForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("btnConfirmSend");
    const fb = document.getElementById("sendFeedback");
    const mergeData = getMergeData();
    mergeData.candidate_email = document.getElementById("send_to_email").value.trim();
    document.getElementById("field_candidate_email").value = mergeData.candidate_email;

    btn.disabled = true;
    btn.textContent = "Sending...";
    fb.hidden = true;

    try {
      const res = await fetch("/api/send-offer", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          offer_id: activeOfferId,
          template_html: editor.innerHTML,
          merge_data: mergeData,
          cc: document.getElementById("send_cc_email").value.trim(),
          cc_campus_crew: Boolean(document.getElementById("send_cc_campus_crew")?.checked),
          subject: document.getElementById("send_subject").value,
          email_body: emailBodyInput.value,
          include_letter_text: document.getElementById("send_include_letter_text").checked,
          include_confirmation_link: sendIncludeConfLink.checked,
          bcc_self: sendBccSelf.checked,
          attach_pdf: true,
          attach_docx: false,
          page_margin: document.getElementById("pageMarginSelect")?.value || "normal",
          smtp: collectSmtpForm(false),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Send failed");

      activeOfferId = data.offer.id;
      activeOfferStatus = data.offer.status || "Sent";
      saveMergePrefs();
      fb.hidden = false;
      fb.className = "feedback-box ok";
      fb.innerHTML = buildVerificationReceiptHtml(data.verification);
      showToast("Offer letter sent!");
      loadOffers();
    } catch (err) {
      fb.hidden = false;
      fb.className = "feedback-box error";
      fb.textContent = err.message;
    } finally {
      btn.disabled = false;
      btn.textContent = "Send Offer Letter";
    }
  });

  // Load & manage saved/sent offers
  async function loadOffers() {
    try {
      const res = await fetch("/api/offers");
      const data = await res.json();
      const offers = data.offers || [];
      if (!offers.length) {
        offersList.innerHTML = `<div class="empty-state">No offers saved or sent yet.</div>`;
        return;
      }

      offersList.innerHTML = offers
        .map((o) => {
          const statusClass = `status-${(o.status || "draft").toLowerCase()}`;
          return `
            <div class="offer-card" data-id="${o.id}">
              <div class="offer-card-top">
                <div>
                  <div class="offer-name">${escapeHtml(o.candidate_name)}</div>
                  <div class="offer-meta">${escapeHtml(o.role_title)} · ${escapeHtml(o.candidate_email || "No email")}</div>
                  <div class="offer-meta">${o.sent_at ? `Sent ${escapeHtml(o.sent_at)}` : `Updated ${escapeHtml(o.updated_at)}`}</div>
                </div>
                <span class="status-pill ${statusClass}">${escapeHtml(o.status)}</span>
              </div>
              <div class="offer-actions">
                <button type="button" class="btn-link js-load-offer">Load</button>
                <a class="btn-link" href="/offer/${encodeURIComponent(o.token)}" target="_blank">Portal</a>
                <a class="btn-link" href="/offer/${encodeURIComponent(o.token)}/download-pdf">.PDF</a>
                <a class="btn-link" href="/offer/${encodeURIComponent(o.token)}/download-docx">.DOCX</a>
                <button type="button" class="btn-link js-delete-offer" style="color:#dc2626;">Delete</button>
              </div>
            </div>
          `;
        })
        .join("");

      offersList.querySelectorAll(".offer-card").forEach((card) => {
        const id = card.dataset.id;
        const offerObj = offers.find((x) => String(x.id) === String(id));

        card.querySelector(".js-load-offer").addEventListener("click", () => {
          applyOfferToStudio(offerObj);
          showToast(`Loaded offer for ${offerObj.candidate_name}`);
        });

        card.querySelector(".js-delete-offer").addEventListener("click", async () => {
          const res = await fetch(`/api/offers/${encodeURIComponent(id)}`, { method: "DELETE" });
          const delData = await res.json().catch(() => ({}));
          if (!res.ok) {
            showToast(delData.error || "Could not move offer to Recycle Bin");
            return;
          }
          if (String(activeOfferId) === String(id)) {
            activeOfferId = null;
            activeOfferStatus = "Draft";
            saveMergePrefs();
          }
          loadOffers();
          showToast(delData.recycle_bin ? "Moved to Recycle Bin (30-day restore)" : "Offer deleted");
        });
      });
    } catch (_) {
      // Ignore refresh error
    }
  }

  function applyOfferToStudio(offerObj) {
    if (!offerObj) return;
    activeOfferId = offerObj.id;
    activeOfferStatus = offerObj.status || "Draft";
    editor.innerHTML = offerObj.template_html || "";
    const m = offerObj.merge_data || {};
    document.querySelectorAll("[data-merge]").forEach((inp) => {
      if (m[inp.dataset.merge] !== undefined) {
        inp.value = m[inp.dataset.merge];
      }
    });
    saveMergePrefs();
    setMode(false);
    updateStats();
    if (window.OfferStudio && window.OfferStudio.applyLockedClauseGuards) {
      window.OfferStudio.applyLockedClauseGuards();
    }
    if (window.OfferStudio && window.OfferStudio.onStateChanged) {
      window.OfferStudio.onStateChanged();
    }
  }

  document.getElementById("btnRefreshOffers").addEventListener("click", () => {
    withSuspense(offersList, () => loadOffers(), SUSPENSE_LOAD_MS);
  });

  document.getElementById("btnNewOfferFromLastTemplate")?.addEventListener("click", () => {
    // Reuse the current/past template HTML verbatim; start a fresh draft for a new candidate
    activeOfferId = null;
    activeOfferStatus = "Draft";
    activeLinkedDocId = "";
    syncActiveDocBadge();
    ["field_candidate_name", "field_greeting_name", "field_candidate_email", "field_institution"].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.value = "";
    });
    const sendTo = document.getElementById("send_to_email");
    if (sendTo) sendTo.value = "";
    setOfferDateToToday();
    setMode(false);
    saveMergePrefs();
    saveIndicator.textContent = "New offer draft (template kept)";
    updateStats();
    showToast("New Offer Letter started with your current template!");
    document.getElementById("field_candidate_name")?.focus();
  });

  // =========================================================================
  // Bulk Dispatch: Real-Time Excel Grid -> Preview All -> Bulk Plain-Text PDF Email
  // =========================================================================
  const BULK_COLS = ["candidate_name", "greeting_name", "candidate_email", "institution"];
  const BULK_COL_LETTERS = ["A", "B", "C", "D"];
  const BULK_PLACEHOLDERS = ["Full Name", "Greeting Name", "email@domain.com", "Institution"];
  const bulkModal = document.getElementById("bulkModal");
  const excelGridWrap = document.getElementById("excelGridWrap");
  const bulkGridBody = document.getElementById("bulkGridBody");
  const excelClipboardSink = document.getElementById("excelClipboardSink");
  const quickPasteBox = document.getElementById("quickPasteBox");
  const quickPasteTextarea = document.getElementById("quickPasteTextarea");
  const excelNameBox = document.getElementById("excelNameBox");
  const excelFormulaInput = document.getElementById("excelFormulaInput");
  const btnBulkUndo = document.getElementById("btnBulkUndo");
  const btnBulkRedo = document.getElementById("btnBulkRedo");
  const bulkStepSheet = document.getElementById("bulkStepSheet");
  const bulkStepPreview = document.getElementById("bulkStepPreview");
  const btnBulkTabSheet = document.getElementById("btnBulkTabSheet");
  const btnBulkTabPreview = document.getElementById("btnBulkTabPreview");
  const bulkSummaryText = document.getElementById("bulkSummaryText");
  const bulkSheetError = document.getElementById("bulkSheetError");
  const bulkPreviewList = document.getElementById("bulkPreviewList");
  const bulkPreviewCount = document.getElementById("bulkPreviewCount");
  const bulkPreviewEmailMeta = document.getElementById("bulkPreviewEmailMeta");
  const bulkPreviewEmailText = document.getElementById("bulkPreviewEmailText");
  const bulkPreviewLetterHtml = document.getElementById("bulkPreviewLetterHtml");
  const bulkFeedback = document.getElementById("bulkFeedback");
  const bulkSubjectInput = document.getElementById("bulk_subject");
  const bulkEmailBodyInput = document.getElementById("bulk_email_body");
  const bulkCcInput = document.getElementById("bulk_cc_email");
  const bulkIncludeLetterInput = document.getElementById("bulk_include_letter_text");
  const bulkIncludeConfLinkInput = document.getElementById("bulk_include_confirmation_link");
  const bulkBccSelfInput = document.getElementById("bulk_bcc_self");
  const btnBulkRetryFailed = document.getElementById("btnBulkRetryFailed");
  const btnBulkSendNow = document.getElementById("btnBulkSendNow");

  if (bulkEmailBodyInput && !bulkEmailBodyInput.value.trim()) {
    bulkEmailBodyInput.value = DEFAULT_EMAIL_BODY;
  }

  let bulkRows = Array.from({ length: 8 }, () => createEmptyBulkRow());
  let selectedPreviewIdx = 0;

  // Real-time Excel selection, edit, fill-handle & undo/redo state
  let selAnchor = { r: 0, c: 0 };
  let selFocus = { r: 0, c: 0 };
  let isDraggingSelection = false;
  let isDraggingFill = false;
  let fillPreviewEndRow = null;
  let editingCell = null; // { r, c } or null
  let bulkUndoStack = [];
  let bulkRedoStack = [];

  function createEmptyBulkRow(seed = {}) {
    return {
      candidate_name: seed.candidate_name || "",
      greeting_name: seed.greeting_name || "",
      candidate_email: seed.candidate_email || "",
      institution: seed.institution || "",
      sendState: seed.sendState || "", // "", "sent", "failed"
      sendError: seed.sendError || "",
    };
  }

  function cloneBulkRows(rows = bulkRows) {
    return rows.map((r) => ({ ...r }));
  }

  function updateUndoRedoButtons() {
    btnBulkUndo.disabled = bulkUndoStack.length === 0;
    btnBulkRedo.disabled = bulkRedoStack.length === 0;
  }

  function pushBulkHistory() {
    bulkUndoStack.push(cloneBulkRows());
    if (bulkUndoStack.length > 50) bulkUndoStack.shift();
    bulkRedoStack = [];
    updateUndoRedoButtons();
  }

  function undoBulkGrid() {
    if (!bulkUndoStack.length) return;
    commitInlineEdit(false);
    bulkRedoStack.push(cloneBulkRows());
    bulkRows = bulkUndoStack.pop();
    clampSelection();
    updateUndoRedoButtons();
    renderBulkGrid();
    showToast("Undone");
  }

  function redoBulkGrid() {
    if (!bulkRedoStack.length) return;
    commitInlineEdit(false);
    bulkUndoStack.push(cloneBulkRows());
    bulkRows = bulkRedoStack.pop();
    clampSelection();
    updateUndoRedoButtons();
    renderBulkGrid();
    showToast("Redone");
  }

  function clampSelection() {
    const maxR = Math.max(0, bulkRows.length - 1);
    const maxC = BULK_COLS.length - 1;
    selAnchor.r = Math.min(Math.max(0, selAnchor.r), maxR);
    selAnchor.c = Math.min(Math.max(0, selAnchor.c), maxC);
    selFocus.r = Math.min(Math.max(0, selFocus.r), maxR);
    selFocus.c = Math.min(Math.max(0, selFocus.c), maxC);
  }

  function getNormalizedRange() {
    clampSelection();
    return {
      minR: Math.min(selAnchor.r, selFocus.r),
      maxR: Math.max(selAnchor.r, selFocus.r),
      minC: Math.min(selAnchor.c, selFocus.c),
      maxC: Math.max(selAnchor.c, selFocus.c),
    };
  }

  function syncFormulaBar() {
    const { minR, maxR, minC, maxC } = getNormalizedRange();
    const startRef = `${BULK_COL_LETTERS[minC]}${minR + 1}`;
    const endRef = `${BULK_COL_LETTERS[maxC]}${maxR + 1}`;
    if (minR === maxR && minC === maxC) {
      excelNameBox.textContent = startRef;
    } else {
      const count = (maxR - minR + 1) * (maxC - minC + 1);
      excelNameBox.textContent = `${startRef}:${endRef} (${count})`;
    }
    if (document.activeElement !== excelFormulaInput) {
      excelFormulaInput.value = bulkRows[selAnchor.r]?.[BULK_COLS[selAnchor.c]] || "";
    }
  }

  function isValidEmailAddress(email) {
    return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test((email || "").trim());
  }

  function getRowValidation(row) {
    const name = (row.candidate_name || "").trim();
    const greeting = (row.greeting_name || "").trim();
    const email = (row.candidate_email || "").trim();
    const inst = (row.institution || "").trim();
    const hasAny = Boolean(name || greeting || email || inst);
    if (!hasAny) {
      return { state: "empty", label: "Empty", valid: false, hasAny: false };
    }
    if (row.sendState === "sent") {
      return { state: "sent", label: "Sent ✓", valid: true, hasAny: true };
    }
    if (row.sendState === "failed") {
      return { state: "error", label: "Failed", valid: true, hasAny: true };
    }
    if (!name) {
      return { state: "error", label: "Missing Name", valid: false, hasAny: true };
    }
    if (!isValidEmailAddress(email)) {
      return { state: "error", label: "Invalid Email", valid: false, hasAny: true };
    }
    return { state: "ready", label: "Ready", valid: true, hasAny: true };
  }

  function updateBulkSummary() {
    let validCount = 0;
    let errorCount = 0;
    bulkRows.forEach((row, idx) => {
      const v = getRowValidation(row);
      if (v.hasAny) {
        if (v.valid) validCount += 1;
        else errorCount += 1;
      }
      const tr = bulkGridBody.querySelector(`tr[data-row-index="${idx}"]`);
      if (tr) {
        tr.classList.toggle("excel-row-invalid", v.hasAny && !v.valid);
        const badge = tr.querySelector(".excel-status-badge");
        if (badge) {
          badge.className = `excel-status-badge excel-status-${v.state}`;
          badge.textContent = v.label;
          badge.title = row.sendError || "";
        }
      }
    });
    bulkSummaryText.textContent = `${validCount} valid candidate${validCount === 1 ? "" : "s"} · ${errorCount} error${errorCount === 1 ? "" : "s"}`;
    btnBulkSendNow.textContent = `Send Bulk Emails (${validCount})`;
  }

  function parseTabularPaste(rawText, delimiter = "\t") {
    const cleaned = (rawText || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
    const lines = cleaned.split("\n");
    while (lines.length && lines[lines.length - 1] === "") {
      lines.pop();
    }
    return lines.map((line) => {
      const cells = [];
      let cur = "";
      let inQuotes = false;
      for (let i = 0; i < line.length; i += 1) {
        const ch = line[i];
        if (ch === '"') {
          if (inQuotes && line[i + 1] === '"') {
            cur += '"';
            i += 1;
          } else {
            inQuotes = !inQuotes;
          }
        } else if (ch === delimiter && !inQuotes) {
          cells.push(cur.trim());
          cur = "";
        } else {
          cur += ch;
        }
      }
      cells.push(cur.trim());
      return cells;
    });
  }

  function parseHtmlTablePaste(rawHtml) {
    if (!rawHtml || !/<table[\s>]/i.test(rawHtml)) return null;
    const doc = new DOMParser().parseFromString(rawHtml, "text/html");
    const trs = Array.from(doc.querySelectorAll("table tr"));
    if (!trs.length) return null;
    const matrix = trs
      .map((tr) =>
        Array.from(tr.querySelectorAll("th, td")).map((cell) =>
          (cell.textContent || "").replace(/\s+/g, " ").trim()
        )
      )
      .filter((row) => row.length > 0);
    return matrix.length ? matrix : null;
  }

  function extractClipboardMatrix(clipboardData) {
    const plain = (clipboardData?.getData("text/plain") || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
    const html = clipboardData?.getData("text/html") || "";
    if (plain.includes("\t")) {
      return parseTabularPaste(plain, "\t");
    }
    const htmlMatrix = parseHtmlTablePaste(html);
    if (htmlMatrix) return htmlMatrix;
    if (plain.includes("\n")) {
      const lines = plain.split("\n").filter((l) => l.trim() !== "");
      if (lines.length > 1 && lines.every((l) => l.includes(","))) {
        return parseTabularPaste(plain, ",");
      }
      return parseTabularPaste(plain, "\t");
    }
    if (plain) return [[plain.trim()]];
    return [];
  }

  function looksLikeHeaderRow(cells) {
    if (!cells || !cells.length) return false;
    const joined = cells.map((c) => c.toLowerCase()).join(" | ");
    return (
      /\b(name|full\s*name|candidate)\b/.test(joined) &&
      /\b(email|e-mail|mail|greeting|institution|college|university)\b/.test(joined)
    );
  }

  function applyClipboardMatrix(matrix) {
    if (!matrix || !matrix.length) return;
    commitInlineEdit(false);
    pushBulkHistory();

    const { minR, maxR, minC, maxC } = getNormalizedRange();
    let rowsToApply = matrix;
    if (minC === 0 && rowsToApply.length > 1 && looksLikeHeaderRow(rowsToApply[0])) {
      rowsToApply = rowsToApply.slice(1);
    }
    if (!rowsToApply.length) return;

    const pRows = rowsToApply.length;
    const pCols = Math.max(...rowsToApply.map((r) => r.length), 1);
    const selRows = maxR - minR + 1;
    const selCols = maxC - minC + 1;
    let pastedCells = 0;

    // Case 1: Single copied value -> fill ALL selected cells (Excel multi-cell fill paste)
    if (pRows === 1 && pCols === 1 && (selRows > 1 || selCols > 1)) {
      const val = rowsToApply[0][0] ?? "";
      for (let r = minR; r <= maxR; r += 1) {
        const targetRow = bulkRows[r];
        targetRow.sendState = "";
        targetRow.sendError = "";
        for (let c = minC; c <= maxC; c += 1) {
          targetRow[BULK_COLS[c]] = val;
          pastedCells += 1;
        }
      }
      renderBulkGrid();
      showToast(`Filled ${pastedCells} selected cells`);
      return;
    }

    // Case 2: Single row copied -> tile across all selected rows if multiple rows selected
    if (pRows === 1 && selRows > 1) {
      const sourceCells = rowsToApply[0];
      for (let r = minR; r <= maxR; r += 1) {
        const targetRow = bulkRows[r];
        targetRow.sendState = "";
        targetRow.sendError = "";
        sourceCells.forEach((val, cOffset) => {
          const cIdx = minC + cOffset;
          if (cIdx < BULK_COLS.length) {
            targetRow[BULK_COLS[cIdx]] = val;
            pastedCells += 1;
          }
        });
      }
      selFocus = { r: maxR, c: Math.min(BULK_COLS.length - 1, minC + pCols - 1) };
      renderBulkGrid();
      showToast(`Pasted row across ${selRows} selected rows`);
      return;
    }

    // Case 3: Multi-row / multi-column block from Excel -> expand rows & paste from anchor
    const neededRows = minR + pRows;
    while (bulkRows.length < neededRows) {
      bulkRows.push(createEmptyBulkRow());
    }
    rowsToApply.forEach((cells, rOffset) => {
      const targetRow = bulkRows[minR + rOffset];
      targetRow.sendState = "";
      targetRow.sendError = "";
      cells.forEach((val, cOffset) => {
        const cIdx = minC + cOffset;
        if (cIdx < BULK_COLS.length) {
          targetRow[BULK_COLS[cIdx]] = val;
          pastedCells += 1;
        }
      });
    });

    selAnchor = { r: minR, c: minC };
    selFocus = {
      r: minR + pRows - 1,
      c: Math.min(BULK_COLS.length - 1, minC + pCols - 1),
    };
    renderBulkGrid();
    showToast(`Pasted ${pRows} row${pRows === 1 ? "" : "s"} (${pastedCells} cells)`);
  }

  function getSelectionTsv() {
    const { minR, maxR, minC, maxC } = getNormalizedRange();
    const lines = [];
    for (let r = minR; r <= maxR; r += 1) {
      const vals = [];
      for (let c = minC; c <= maxC; c += 1) {
        vals.push(bulkRows[r]?.[BULK_COLS[c]] || "");
      }
      lines.push(vals.join("\t"));
    }
    return lines.join("\n");
  }

  function clearSelectedCells(label = "Cleared") {
    const { minR, maxR, minC, maxC } = getNormalizedRange();
    pushBulkHistory();
    let cleared = 0;
    for (let r = minR; r <= maxR; r += 1) {
      const row = bulkRows[r];
      row.sendState = "";
      row.sendError = "";
      for (let c = minC; c <= maxC; c += 1) {
        if (row[BULK_COLS[c]]) cleared += 1;
        row[BULK_COLS[c]] = "";
      }
    }
    renderBulkGrid();
    if (cleared) showToast(`${label} ${cleared} cell${cleared === 1 ? "" : "s"}`);
  }

  function fillDownSelection() {
    const { minR, maxR, minC, maxC } = getNormalizedRange();
    if (minR === maxR && minR === 0) {
      showToast("Select multiple rows (or a row below row 1) to Fill Down");
      return;
    }
    pushBulkHistory();
    if (minR === maxR) {
      // Single row selected -> copy from row above (exact Excel Ctrl+D behavior)
      const targetRow = bulkRows[minR];
      targetRow.sendState = "";
      targetRow.sendError = "";
      for (let c = minC; c <= maxC; c += 1) {
        targetRow[BULK_COLS[c]] = bulkRows[minR - 1][BULK_COLS[c]];
      }
    } else {
      for (let r = minR + 1; r <= maxR; r += 1) {
        const targetRow = bulkRows[r];
        targetRow.sendState = "";
        targetRow.sendError = "";
        for (let c = minC; c <= maxC; c += 1) {
          targetRow[BULK_COLS[c]] = bulkRows[minR][BULK_COLS[c]];
        }
      }
    }
    renderBulkGrid();
    showToast("Filled down");
  }

  function commitInlineEdit(keepFocusOnWrap = true) {
    if (!editingCell) return;
    const inp = bulkGridBody.querySelector(".excel-cell-edit");
    if (inp) {
      const { r, c } = editingCell;
      const colKey = BULK_COLS[c];
      const nextVal = inp.value;
      if (bulkRows[r] && bulkRows[r][colKey] !== nextVal) {
        pushBulkHistory();
        bulkRows[r][colKey] = nextVal;
        bulkRows[r].sendState = "";
        bulkRows[r].sendError = "";
      }
    }
    editingCell = null;
    renderBulkGrid();
    if (keepFocusOnWrap) excelGridWrap.focus({ preventScroll: true });
  }

  function startInlineEdit(r, c, initialText = null) {
    clampSelection();
    editingCell = { r, c };
    selAnchor = { r, c };
    selFocus = { r, c };
    renderBulkGrid();
    const inp = bulkGridBody.querySelector(".excel-cell-edit");
    if (inp) {
      if (initialText !== null) {
        inp.value = initialText;
        inp.setSelectionRange(initialText.length, initialText.length);
      } else {
        inp.select();
      }
      inp.focus();
    }
  }

  function updateSelectionVisuals() {
    const { minR, maxR, minC, maxC } = getNormalizedRange();

    document.querySelectorAll(".excel-col-header").forEach((th) => {
      const c = Number(th.dataset.colIdx);
      th.classList.toggle("col-selected", c >= minC && c <= maxC);
    });

    bulkGridBody.querySelectorAll(".excel-fill-handle").forEach((el) => el.remove());

    bulkGridBody.querySelectorAll("tr").forEach((tr) => {
      const r = Number(tr.dataset.rowIndex);
      const rowNumTd = tr.querySelector(".col-row-num");
      if (rowNumTd) rowNumTd.classList.toggle("row-selected", r >= minR && r <= maxR);

      tr.querySelectorAll("td.excel-cell").forEach((td) => {
        const c = Number(td.dataset.col);
        const inRange = r >= minR && r <= maxR && c >= minC && c <= maxC;
        const isActive = r === selAnchor.r && c === selAnchor.c;
        const isFillTarget =
          isDraggingFill &&
          fillPreviewEndRow !== null &&
          r > maxR &&
          r <= fillPreviewEndRow &&
          c >= minC &&
          c <= maxC;

        td.classList.toggle("cell-in-range", inRange);
        td.classList.toggle("cell-active", isActive);
        td.classList.toggle("cell-edge-top", inRange && r === minR);
        td.classList.toggle("cell-edge-bottom", inRange && r === maxR);
        td.classList.toggle("cell-edge-left", inRange && c === minC);
        td.classList.toggle("cell-edge-right", inRange && c === maxC);
        td.classList.toggle("cell-fill-target", isFillTarget);

        if (r === maxR && c === maxC && !editingCell) {
          const handle = document.createElement("div");
          handle.className = "excel-fill-handle";
          handle.title = "Drag down to fill cells";
          handle.addEventListener("mousedown", (e) => {
            e.preventDefault();
            e.stopPropagation();
            isDraggingFill = true;
            fillPreviewEndRow = maxR;
          });
          td.appendChild(handle);
        }
      });
    });

    syncFormulaBar();
  }

  function renderBulkGrid() {
    bulkGridBody.innerHTML = bulkRows
      .map((row, idx) => {
        const v = getRowValidation(row);
        const rowClass = v.hasAny && !v.valid ? "excel-row-invalid" : "";
        const cellHtml = BULK_COLS.map((colKey, cIdx) => {
          const val = row[colKey] || "";
          if (editingCell && editingCell.r === idx && editingCell.c === cIdx) {
            return `<td class="excel-cell" data-row="${idx}" data-col="${cIdx}"><input type="text" class="excel-cell-edit" value="${escapeHtml(val)}" /></td>`;
          }
          const shown = val ? escapeHtml(val) : escapeHtml(BULK_PLACEHOLDERS[cIdx]);
          const phClass = val ? "" : "is-placeholder";
          return `<td class="excel-cell" data-row="${idx}" data-col="${cIdx}"><div class="excel-cell-display ${phClass}">${shown}</div></td>`;
        }).join("");

        return `
          <tr data-row-index="${idx}" class="${rowClass}">
            <td class="col-row-num" data-row-select="${idx}" title="Click or drag to select row">${idx + 1}</td>
            ${cellHtml}
            <td class="col-status"><span class="excel-status-badge excel-status-${v.state}" title="${escapeHtml(row.sendError)}">${v.label}</span></td>
            <td class="col-action">
              <div class="excel-row-actions">
                <button type="button" class="btn-link js-bulk-row-preview" title="Preview this candidate">Preview</button>
                <button type="button" class="btn-link js-bulk-row-del" style="color:#dc2626;" title="Delete row">✕</button>
              </div>
            </td>
          </tr>
        `;
      })
      .join("");

    bulkGridBody.querySelectorAll("td.excel-cell").forEach((td) => {
      const r = Number(td.dataset.row);
      const c = Number(td.dataset.col);

      td.addEventListener("mousedown", (e) => {
        if (e.button !== 0 || e.target.classList.contains("excel-fill-handle")) return;
        if (editingCell && (editingCell.r !== r || editingCell.c !== c)) {
          commitInlineEdit(false);
        }
        if (editingCell && editingCell.r === r && editingCell.c === c) return;

        e.preventDefault();
        if (e.shiftKey) {
          selFocus = { r, c };
        } else {
          selAnchor = { r, c };
          selFocus = { r, c };
        }
        isDraggingSelection = true;
        updateSelectionVisuals();
        excelGridWrap.focus({ preventScroll: true });
      });

      td.addEventListener("mouseenter", () => {
        if (isDraggingSelection) {
          selFocus = { r, c };
          updateSelectionVisuals();
        } else if (isDraggingFill) {
          const { maxR } = getNormalizedRange();
          fillPreviewEndRow = Math.max(maxR, r);
          updateSelectionVisuals();
        }
      });

      td.addEventListener("dblclick", () => {
        startInlineEdit(r, c);
      });
    });

    const editInp = bulkGridBody.querySelector(".excel-cell-edit");
    if (editInp && editingCell) {
      const { r, c } = editingCell;
      editInp.addEventListener("input", () => {
        excelFormulaInput.value = editInp.value;
      });
      editInp.addEventListener("paste", (e) => {
        const matrix = extractClipboardMatrix(e.clipboardData || window.clipboardData);
        if (matrix.length > 1 || (matrix[0] && matrix[0].length > 1)) {
          e.preventDefault();
          applyClipboardMatrix(matrix);
        }
      });
      editInp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          commitInlineEdit(true);
          const nextR = Math.min(bulkRows.length - 1, r + (e.shiftKey ? -1 : 1));
          selAnchor = { r: nextR, c };
          selFocus = { r: nextR, c };
          updateSelectionVisuals();
        } else if (e.key === "Tab") {
          e.preventDefault();
          commitInlineEdit(true);
          const nextC = Math.min(BULK_COLS.length - 1, Math.max(0, c + (e.shiftKey ? -1 : 1)));
          selAnchor = { r, c: nextC };
          selFocus = { r, c: nextC };
          updateSelectionVisuals();
        } else if (e.key === "Escape") {
          e.preventDefault();
          editingCell = null;
          renderBulkGrid();
          excelGridWrap.focus({ preventScroll: true });
        }
      });
      editInp.addEventListener("blur", () => {
        setTimeout(() => {
          if (editingCell && document.activeElement !== editInp) {
            commitInlineEdit(false);
          }
        }, 0);
      });
    }

    bulkGridBody.querySelectorAll("[data-row-select]").forEach((rowTd) => {
      const r = Number(rowTd.dataset.rowSelect);
      rowTd.addEventListener("mousedown", (e) => {
        e.preventDefault();
        commitInlineEdit(false);
        if (e.shiftKey) {
          selAnchor = { r: selAnchor.r, c: 0 };
          selFocus = { r, c: BULK_COLS.length - 1 };
        } else {
          selAnchor = { r, c: 0 };
          selFocus = { r, c: BULK_COLS.length - 1 };
        }
        isDraggingSelection = true;
        updateSelectionVisuals();
        excelGridWrap.focus({ preventScroll: true });
      });
      rowTd.addEventListener("mouseenter", () => {
        if (isDraggingSelection) {
          selFocus = { r, c: BULK_COLS.length - 1 };
          updateSelectionVisuals();
        } else if (isDraggingFill) {
          const { maxR } = getNormalizedRange();
          fillPreviewEndRow = Math.max(maxR, r);
          updateSelectionVisuals();
        }
      });
    });

    bulkGridBody.querySelectorAll("tr").forEach((tr) => {
      const rIdx = Number(tr.dataset.rowIndex);
      tr.querySelector(".js-bulk-row-preview").addEventListener("click", () => {
        commitInlineEdit(false);
        const activeRows = getNonEmptyBulkRows();
        const foundIdx = activeRows.findIndex((x) => x.origIndex === rIdx);
        if (foundIdx === -1) {
          bulkSheetError.hidden = false;
          bulkSheetError.textContent = `Row ${rIdx + 1} is empty. Enter or paste candidate details first.`;
          return;
        }
        openBulkPreviewStep(foundIdx);
      });

      tr.querySelector(".js-bulk-row-del").addEventListener("click", () => {
        commitInlineEdit(false);
        pushBulkHistory();
        if (bulkRows.length <= 1) {
          bulkRows = [createEmptyBulkRow()];
        } else {
          bulkRows.splice(rIdx, 1);
        }
        clampSelection();
        renderBulkGrid();
      });
    });

    updateBulkSummary();
    updateSelectionVisuals();
  }

  document.addEventListener("mouseup", () => {
    if (isDraggingSelection) {
      isDraggingSelection = false;
    }
    if (isDraggingFill) {
      const { minR, maxR, minC, maxC } = getNormalizedRange();
      const targetEnd = fillPreviewEndRow;
      isDraggingFill = false;
      fillPreviewEndRow = null;
      if (targetEnd !== null && targetEnd > maxR) {
        pushBulkHistory();
        const srcHeight = maxR - minR + 1;
        for (let r = maxR + 1; r <= targetEnd; r += 1) {
          const srcRow = bulkRows[minR + ((r - minR) % srcHeight)];
          const dstRow = bulkRows[r];
          dstRow.sendState = "";
          dstRow.sendError = "";
          for (let c = minC; c <= maxC; c += 1) {
            dstRow[BULK_COLS[c]] = srcRow[BULK_COLS[c]];
          }
        }
        selFocus = { r: targetEnd, c: maxC };
        renderBulkGrid();
        showToast(`Filled ${targetEnd - maxR} row${targetEnd - maxR === 1 ? "" : "s"}`);
      } else {
        updateSelectionVisuals();
      }
    }
  });

  // Column header & Select All clicks
  document.querySelectorAll(".excel-col-header").forEach((th) => {
    th.addEventListener("mousedown", (e) => {
      e.preventDefault();
      commitInlineEdit(false);
      const colIdx = Number(th.dataset.colIdx);
      const lastRow = Math.max(0, bulkRows.length - 1);
      if (e.shiftKey) {
        selAnchor = { r: 0, c: selAnchor.c };
        selFocus = { r: lastRow, c: colIdx };
      } else {
        selAnchor = { r: 0, c: colIdx };
        selFocus = { r: lastRow, c: colIdx };
      }
      updateSelectionVisuals();
      excelGridWrap.focus({ preventScroll: true });
    });
  });

  document.getElementById("excelSelectAllBtn").addEventListener("mousedown", (e) => {
    e.preventDefault();
    commitInlineEdit(false);
    selAnchor = { r: 0, c: 0 };
    selFocus = { r: Math.max(0, bulkRows.length - 1), c: BULK_COLS.length - 1 };
    updateSelectionVisuals();
    excelGridWrap.focus({ preventScroll: true });
  });

  // Formula bar real-time sync
  excelFormulaInput.addEventListener("input", () => {
    const { r, c } = selAnchor;
    if (!bulkRows[r]) return;
    bulkRows[r][BULK_COLS[c]] = excelFormulaInput.value;
    bulkRows[r].sendState = "";
    bulkRows[r].sendError = "";
    const cellDisplay = bulkGridBody.querySelector(`td.excel-cell[data-row="${r}"][data-col="${c}"] .excel-cell-display`);
    if (cellDisplay) {
      const v = excelFormulaInput.value;
      cellDisplay.textContent = v || BULK_PLACEHOLDERS[c];
      cellDisplay.classList.toggle("is-placeholder", !v);
    }
    bulkSheetError.hidden = true;
    updateBulkSummary();
  });

  excelFormulaInput.addEventListener("paste", (e) => {
    const matrix = extractClipboardMatrix(e.clipboardData || window.clipboardData);
    if (matrix.length > 1 || (matrix[0] && matrix[0].length > 1)) {
      e.preventDefault();
      applyClipboardMatrix(matrix);
      excelGridWrap.focus({ preventScroll: true });
    }
  });

  excelFormulaInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      const nextR = Math.min(bulkRows.length - 1, selAnchor.r + 1);
      selAnchor = { r: nextR, c: selAnchor.c };
      selFocus = { r: nextR, c: selAnchor.c };
      updateSelectionVisuals();
      excelGridWrap.focus({ preventScroll: true });
    }
  });

  async function copyTextToClipboard(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (_) {
      excelClipboardSink.value = text;
      excelClipboardSink.focus({ preventScroll: true });
      excelClipboardSink.select();
      let copied = false;
      try {
        copied = document.execCommand("copy");
      } catch (_) {
        copied = false;
      }
      excelClipboardSink.value = "";
      excelGridWrap.focus({ preventScroll: true });
      return copied;
    }
  }

  // Global Excel shortcuts (Ctrl+V/C/X/Z/Y/D) whenever Step 1 Excel Sheet is open and not typing in an input
  document.addEventListener("keydown", async (e) => {
    if (bulkModal.hidden || bulkStepSheet.hidden || editingCell) return;
    const activeEl = document.activeElement;
    if (activeEl && (activeEl.tagName === "INPUT" || activeEl.tagName === "TEXTAREA" || activeEl.isContentEditable)) {
      if (activeEl !== excelClipboardSink) return;
    }

    const ctrl = e.ctrlKey || e.metaKey;
    const keyLower = e.key.toLowerCase();

    if (ctrl && keyLower === "v") {
      excelClipboardSink.value = "";
      excelClipboardSink.focus({ preventScroll: true });
      return;
    }
    if (ctrl && keyLower === "z") {
      e.preventDefault();
      if (e.shiftKey) redoBulkGrid();
      else undoBulkGrid();
      return;
    }
    if (ctrl && keyLower === "y") {
      e.preventDefault();
      redoBulkGrid();
      return;
    }
    if (ctrl && keyLower === "d") {
      e.preventDefault();
      fillDownSelection();
      return;
    }
    if (ctrl && (keyLower === "c" || keyLower === "x")) {
      e.preventDefault();
      const tsv = getSelectionTsv();
      await copyTextToClipboard(tsv);
      if (keyLower === "x") clearSelectedCells("Cut");
      else showToast("Copied selected Excel cells");
    }
  });

  // Real-time Excel grid navigation & inline edit trigger
  excelGridWrap.addEventListener("keydown", (e) => {
    if (editingCell) return;
    const ctrl = e.ctrlKey || e.metaKey;
    const keyLower = e.key.toLowerCase();

    if (ctrl && keyLower === "a") {
      e.preventDefault();
      selAnchor = { r: 0, c: 0 };
      selFocus = { r: Math.max(0, bulkRows.length - 1), c: BULK_COLS.length - 1 };
      updateSelectionVisuals();
      return;
    }
    if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      clearSelectedCells("Cleared");
      return;
    }
    if (e.key === "F2" || e.key === "Enter") {
      e.preventDefault();
      startInlineEdit(selAnchor.r, selAnchor.c);
      return;
    }

    const moveMap = {
      ArrowUp: [-1, 0],
      ArrowDown: [1, 0],
      ArrowLeft: [0, -1],
      ArrowRight: [0, 1],
      Tab: [0, e.shiftKey ? -1 : 1],
    };
    if (moveMap[e.key]) {
      e.preventDefault();
      const [dr, dc] = moveMap[e.key];
      if (e.shiftKey && e.key !== "Tab") {
        selFocus = {
          r: Math.min(bulkRows.length - 1, Math.max(0, selFocus.r + dr)),
          c: Math.min(BULK_COLS.length - 1, Math.max(0, selFocus.c + dc)),
        };
      } else {
        let nextR = selAnchor.r + dr;
        if (nextR >= bulkRows.length) {
          bulkRows.push(createEmptyBulkRow());
          renderBulkGrid();
        }
        nextR = Math.min(bulkRows.length - 1, Math.max(0, nextR));
        const nextC = Math.min(BULK_COLS.length - 1, Math.max(0, selAnchor.c + dc));
        selAnchor = { r: nextR, c: nextC };
        selFocus = { r: nextR, c: nextC };
      }
      updateSelectionVisuals();
      return;
    }

    // Typing any printable key starts editing the active cell immediately like Excel
    if (!ctrl && !e.altKey && e.key.length === 1) {
      e.preventDefault();
      startInlineEdit(selAnchor.r, selAnchor.c, e.key);
    }
  });

  let lastSinkPasteAt = 0;

  // Native paste target for the Excel grid (works reliably across all browsers)
  excelClipboardSink.addEventListener("paste", (e) => {
    e.preventDefault();
    e.stopPropagation();
    lastSinkPasteAt = Date.now();
    const matrix = extractClipboardMatrix(e.clipboardData || window.clipboardData);
    excelClipboardSink.value = "";
    if (matrix.length) {
      applyClipboardMatrix(matrix);
    }
    excelGridWrap.focus({ preventScroll: true });
  });

  excelClipboardSink.addEventListener("input", () => {
    const raw = excelClipboardSink.value;
    excelClipboardSink.value = "";
    if (!raw || Date.now() - lastSinkPasteAt < 100) return;
    const matrix = raw.includes("\t") || raw.includes("\n")
      ? parseTabularPaste(raw, "\t")
      : [[raw.trim()]];
    if (matrix.length) {
      applyClipboardMatrix(matrix);
    }
    excelGridWrap.focus({ preventScroll: true });
  });

  // Global paste fallback while Bulk Step 1 is active
  document.addEventListener("paste", (e) => {
    if (bulkModal.hidden || bulkStepSheet.hidden) return;
    if (Date.now() - lastSinkPasteAt < 100) return;
    const activeEl = document.activeElement;
    if (activeEl === excelFormulaInput || activeEl === excelClipboardSink || activeEl === quickPasteTextarea) return;
    if (activeEl && activeEl.classList.contains("excel-cell-edit")) return;

    const matrix = extractClipboardMatrix(e.clipboardData || window.clipboardData);
    if (matrix.length) {
      e.preventDefault();
      applyClipboardMatrix(matrix);
      excelGridWrap.focus({ preventScroll: true });
    }
  });

  quickPasteTextarea.addEventListener("paste", (e) => {
    const matrix = extractClipboardMatrix(e.clipboardData || window.clipboardData);
    if (matrix.length) {
      e.preventDefault();
      applyClipboardMatrix(matrix);
      quickPasteTextarea.value = "";
      quickPasteBox.hidden = true;
      excelGridWrap.focus({ preventScroll: true });
    }
  });

  document.getElementById("btnCloseQuickPaste").addEventListener("click", () => {
    quickPasteBox.hidden = true;
    excelGridWrap.focus({ preventScroll: true });
  });

  document.getElementById("btnBulkPasteClipboard").addEventListener("click", async () => {
    try {
      const text = await navigator.clipboard.readText();
      if (text) {
        const matrix = text.includes("\t") || text.includes("\n")
          ? parseTabularPaste(text, "\t")
          : [[text.trim()]];
        applyClipboardMatrix(matrix);
        quickPasteBox.hidden = true;
        excelGridWrap.focus({ preventScroll: true });
        return;
      }
    } catch (_) {
      // Clipboard API blocked on HTTP or permission denied -> show quick paste box
    }
    quickPasteBox.hidden = false;
    quickPasteTextarea.value = "";
    quickPasteTextarea.focus();
    showToast("Press Ctrl+V in the paste box to load Excel rows");
  });

  document.getElementById("btnBulkFillDown").addEventListener("click", () => {
    fillDownSelection();
    excelGridWrap.focus({ preventScroll: true });
  });
  btnBulkUndo.addEventListener("click", undoBulkGrid);
  btnBulkRedo.addEventListener("click", redoBulkGrid);

  function getNonEmptyBulkRows() {
    const out = [];
    bulkRows.forEach((row, idx) => {
      const v = getRowValidation(row);
      if (v.hasAny) {
        out.push({ ...row, origIndex: idx, validation: v });
      }
    });
    return out;
  }

  function validateAllNonEmptyRows() {
    const active = getNonEmptyBulkRows();
    if (!active.length) {
      return { ok: false, message: "Please enter or paste at least one candidate row from Excel." };
    }
    const invalid = active.filter((r) => !r.validation.valid);
    if (invalid.length) {
      const firstBad = invalid[0];
      return {
        ok: false,
        message: `Row ${firstBad.origIndex + 1} has an error (${firstBad.validation.label}). Fix or remove invalid rows before previewing/sending.`,
      };
    }
    return { ok: true, rows: active };
  }

  function buildCandidateMergeData(row) {
    const base = getMergeData();
    const cName = (row.candidate_name || "").trim();
    const gName = (row.greeting_name || "").trim() || cName;
    const cEmail = (row.candidate_email || "").trim();
    const inst = (row.institution || "").trim();
    return {
      ...base,
      candidate_name: cName,
      greeting_name: gName,
      candidate_email: cEmail,
      institution: inst || base.institution || "",
    };
  }

  function renderBulkPreviewDetails() {
    const active = getNonEmptyBulkRows();
    if (!active.length) {
      bulkPreviewCount.textContent = "0 Candidates";
      bulkPreviewList.innerHTML = `<div class="empty-state">No candidate rows yet.</div>`;
      bulkPreviewEmailMeta.textContent = "";
      bulkPreviewEmailText.textContent = "";
      bulkPreviewLetterHtml.innerHTML = "";
      btnBulkSendNow.disabled = true;
      btnBulkSendNow.textContent = "Send Bulk Emails (0)";
      return;
    }

    if (selectedPreviewIdx < 0) selectedPreviewIdx = 0;
    if (selectedPreviewIdx >= active.length) selectedPreviewIdx = active.length - 1;

    const validCount = active.filter((r) => r.validation.valid).length;
    bulkPreviewCount.textContent = `Candidate ${selectedPreviewIdx + 1} of ${active.length}`;
    btnBulkSendNow.disabled = validCount === 0 || validCount !== active.length;
    btnBulkSendNow.textContent = `Send Bulk Emails (${validCount})`;

    bulkPreviewList.innerHTML = active
      .map((item, i) => {
        const badgeClass = `excel-status-${item.validation.state}`;
        const activeClass = i === selectedPreviewIdx ? "active" : "";
        return `
          <button type="button" class="bulk-candidate-item ${activeClass}" data-preview-idx="${i}">
            <div>
              <div class="bulk-candidate-title">${i + 1}. ${escapeHtml(item.candidate_name || "(No Name)")}</div>
              <div class="bulk-candidate-sub">Dear ${escapeHtml(item.greeting_name || item.candidate_name || "-")} · ${escapeHtml(item.candidate_email || "No email")}</div>
            </div>
            <span class="excel-status-badge ${badgeClass}">${item.validation.label}</span>
          </button>
        `;
      })
      .join("");

    bulkPreviewList.querySelectorAll("[data-preview-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectedPreviewIdx = Number(btn.dataset.previewIdx);
        renderBulkPreviewDetails();
      });
    });

    const current = active[selectedPreviewIdx];
    const mergeData = buildCandidateMergeData(current);
    const renderedLetter = renderMergeHtml(editor.innerHTML, mergeData);
    const subjectText = renderPlainMerge(bulkSubjectInput.value, mergeData);
    const sampleUrl = `${window.location.origin}/offer/<unique-token>`;
    const emailBodyText = buildEmailPreviewText(
      bulkEmailBodyInput.value,
      mergeData,
      bulkIncludeConfLinkInput.checked,
      bulkIncludeLetterInput.checked,
      sampleUrl
    );

    const safeName = (mergeData.candidate_name || "Candidate")
      .replace(/[^a-zA-Z0-9_-]+/g, "_")
      .replace(/^_+|_+$/g, "") || "Candidate";

    const crewChecked = Boolean(document.getElementById("bulk_cc_campus_crew")?.checked);
    const rawCc = bulkCcInput.value.trim();
    const ccDisplay = [rawCc, crewChecked ? "campuscrew@hackerrank.com" : ""].filter(Boolean).join(", ");
    const linkBadge = bulkIncludeConfLinkInput.checked ? "Confirmation Link: Included" : "Confirmation Link: Off";
    bulkPreviewEmailMeta.innerHTML =
      `<div><strong>To:</strong> ${escapeHtml(mergeData.candidate_email || "(missing)")}${ccDisplay ? ` &nbsp;|&nbsp; <strong>CC:</strong> ${escapeHtml(ccDisplay)}` : ""}</div>` +
      `<div><strong>Subject:</strong> ${escapeHtml(subjectText)}</div>` +
      `<div><strong>Attachment:</strong> <code>${(bulkSubjectInput.value || "").toLowerCase().includes("completion letter") ? "Completion_Letter" : "Offer_Letter"}_${escapeHtml(safeName)}.pdf</code> · ${linkBadge}</div>`;
    bulkPreviewEmailText.textContent = emailBodyText;
    bulkPreviewLetterHtml.innerHTML = renderedLetter;
  }

  function setBulkStep(stepName) {
    commitInlineEdit(false);
    const isPreview = stepName === "preview";
    bulkStepSheet.hidden = isPreview;
    bulkStepPreview.hidden = !isPreview;
    btnBulkTabSheet.classList.toggle("active", !isPreview);
    btnBulkTabPreview.classList.toggle("active", isPreview);
    if (isPreview) {
      renderBulkPreviewDetails();
    } else {
      excelGridWrap.focus({ preventScroll: true });
    }
  }

  function openBulkPreviewStep(targetIdx = 0) {
    commitInlineEdit(false);
    const check = validateAllNonEmptyRows();
    if (!check.ok) {
      bulkSheetError.hidden = false;
      bulkSheetError.textContent = check.message;
      return;
    }
    bulkSheetError.hidden = true;
    selectedPreviewIdx = targetIdx;
    setBulkStep("preview");
    const listBox = document.getElementById("bulkPreviewList");
    const emailPre = document.getElementById("bulkPreviewEmailText");
    const letterBox = document.getElementById("bulkPreviewLetterHtml");
    withSectionSuspense(
      [
        { el: listBox, variant: "cards", count: 3 },
        { el: emailPre, variant: "preview", count: 1 },
        { el: letterBox, variant: "preview", count: 1 },
      ],
      () => renderBulkPreviewDetails(),
      SUSPENSE_LOAD_MS
    );
  }

  document.getElementById("btnOpenBulkModal").addEventListener("click", () => {
    bulkSheetError.hidden = true;
    bulkFeedback.hidden = true;
    if (!bulkSubjectInput.value.trim()) {
      bulkSubjectInput.value = document.getElementById("send_subject").value;
    }
    if (!bulkEmailBodyInput.value.trim()) {
      bulkEmailBodyInput.value = emailBodyInput.value || DEFAULT_EMAIL_BODY;
    }
    renderBulkGrid();
    setBulkStep("sheet");
    refreshOfferEmailTemplates();
    openModal("bulkModal");
    setTimeout(() => excelGridWrap.focus({ preventScroll: true }), 40);
  });

  btnBulkTabSheet.addEventListener("click", () => setBulkStep("sheet"));
  btnBulkTabPreview.addEventListener("click", () => openBulkPreviewStep(selectedPreviewIdx));
  document.getElementById("btnBulkGoPreview").addEventListener("click", () => openBulkPreviewStep(0));
  document.getElementById("btnBulkBackSheet").addEventListener("click", () => setBulkStep("sheet"));

  document.getElementById("btnBulkAddRow").addEventListener("click", () => {
    pushBulkHistory();
    bulkRows.push(createEmptyBulkRow());
    renderBulkGrid();
  });

  document.getElementById("btnBulkAdd5Rows").addEventListener("click", () => {
    pushBulkHistory();
    for (let i = 0; i < 5; i += 1) bulkRows.push(createEmptyBulkRow());
    renderBulkGrid();
  });

  document.getElementById("btnBulkClear").addEventListener("click", () => {
    pushBulkHistory();
    bulkRows = Array.from({ length: 8 }, () => createEmptyBulkRow());
    selAnchor = { r: 0, c: 0 };
    selFocus = { r: 0, c: 0 };
    bulkSheetError.hidden = true;
    bulkFeedback.hidden = true;
    renderBulkGrid();
  });

  document.getElementById("bulkCsvInput").addEventListener("change", (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      const raw = String(reader.result || "");
      const delimiter = raw.includes("\t") ? "\t" : ",";
      const parsed = parseTabularPaste(raw, delimiter);
      let rows = parsed;
      if (rows.length && looksLikeHeaderRow(rows[0])) {
        rows = rows.slice(1);
      }
      if (!rows.length) {
        showToast("CSV file had no data rows");
        return;
      }
      pushBulkHistory();
      bulkRows = rows.map((cells) =>
        createEmptyBulkRow({
          candidate_name: cells[0] || "",
          greeting_name: cells[1] || "",
          candidate_email: cells[2] || "",
          institution: cells[3] || "",
        })
      );
      selAnchor = { r: 0, c: 0 };
      selFocus = { r: 0, c: 0 };
      renderBulkGrid();
      showToast(`Imported ${bulkRows.length} rows from ${file.name}`);
    };
    reader.readAsText(file);
    e.target.value = "";
  });

  document.getElementById("btnBulkPrevCandidate").addEventListener("click", () => {
    if (selectedPreviewIdx > 0) {
      selectedPreviewIdx -= 1;
      renderBulkPreviewDetails();
    }
  });

  document.getElementById("btnBulkNextCandidate").addEventListener("click", () => {
    const active = getNonEmptyBulkRows();
    if (selectedPreviewIdx < active.length - 1) {
      selectedPreviewIdx += 1;
      renderBulkPreviewDetails();
    }
  });

  [bulkSubjectInput, bulkEmailBodyInput, bulkCcInput, document.getElementById("bulk_cc_campus_crew"), bulkIncludeLetterInput, bulkIncludeConfLinkInput].forEach((el) => {
    el.addEventListener("input", () => {
      if (!bulkStepPreview.hidden) renderBulkPreviewDetails();
    });
    el.addEventListener("change", () => {
      if (!bulkStepPreview.hidden) renderBulkPreviewDetails();
    });
  });

  async function executeBulkSend(rowsToSend) {
    btnBulkSendNow.disabled = true;
    btnBulkRetryFailed.hidden = true;
    btnBulkSendNow.textContent = `Sending & Verifying ${rowsToSend.length} PDF Email${rowsToSend.length === 1 ? "" : "s"}...`;
    bulkFeedback.hidden = true;

    try {
      const res = await fetch("/api/bulk-send-offers", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          template_html: editor.innerHTML,
          base_merge_data: getMergeData(),
          candidates: rowsToSend.map((r) => ({
            candidate_name: r.candidate_name.trim(),
            greeting_name: r.greeting_name.trim(),
            candidate_email: r.candidate_email.trim(),
            institution: r.institution.trim(),
          })),
          cc: bulkCcInput.value.trim(),
          cc_campus_crew: Boolean(document.getElementById("bulk_cc_campus_crew")?.checked),
          subject: bulkSubjectInput.value,
          email_body: bulkEmailBodyInput.value,
          include_letter_text: bulkIncludeLetterInput.checked,
          include_confirmation_link: bulkIncludeConfLinkInput.checked,
          bcc_self: bulkBccSelfInput.checked,
          smtp: collectSmtpForm(false),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Bulk dispatch failed");

      (data.results || []).forEach((item) => {
        const orig = rowsToSend[item.index];
        if (!orig) return;
        const targetRow = bulkRows[orig.origIndex];
        if (targetRow) {
          targetRow.sendState = item.ok ? "sent" : "failed";
          targetRow.sendError = item.error || (item.message_id ? `Verified ${item.message_id}` : "");
        }
      });

      renderBulkGrid();
      renderBulkPreviewDetails();
      loadOffers();

      const failedCount = Number(data.failed_count || 0);
      btnBulkRetryFailed.hidden = failedCount === 0;
      bulkFeedback.hidden = false;
      if (failedCount === 0) {
        bulkFeedback.className = "feedback-box ok";
        const firstEmail = rowsToSend[0]?.candidate_email?.trim() || "";
        bulkFeedback.innerHTML =
          data.sent_count === 1 && firstEmail
            ? `Mail sent to <strong>${escapeHtml(firstEmail)}</strong>`
            : `Mail sent to <strong>${data.sent_count} recipients</strong>`;
        showToast(`Mail sent (${data.sent_count})`);
      } else {
        bulkFeedback.className = "feedback-box error";
        bulkFeedback.textContent = `Sent ${data.sent_count}, failed ${failedCount}. Fix or click Retry Failed Only.`;
      }
    } catch (err) {
      bulkFeedback.hidden = false;
      bulkFeedback.className = "feedback-box error";
      bulkFeedback.textContent = err.message;
    } finally {
      btnBulkSendNow.disabled = false;
      updateBulkSummary();
    }
  }

  btnBulkSendNow.addEventListener("click", async () => {
    const check = validateAllNonEmptyRows();
    if (!check.ok) {
      bulkFeedback.hidden = false;
      bulkFeedback.className = "feedback-box error";
      bulkFeedback.textContent = check.message;
      return;
    }
    await executeBulkSend(check.rows);
  });

  btnBulkRetryFailed.addEventListener("click", async () => {
    const failedRows = getNonEmptyBulkRows().filter((r) => r.sendState === "failed");
    if (!failedRows.length) return;
    await executeBulkSend(failedRows);
  });

  document.getElementById("btnSidebarPdf").addEventListener("click", () => {
    document.getElementById("btnExportPdf").click();
  });

  document.getElementById("btnSidebarSend").addEventListener("click", () => {
    document.getElementById("btnOpenSendModal").click();
  });

  // Theme switcher (HackerRank Light+Dark hybrid / Dark / Light)
  const THEME_MODES = [
    { key: "hybrid", label: "Theme: Light+Dark" },
    { key: "dark", label: "Theme: Dark" },
    { key: "light", label: "Theme: Light" },
  ];
  const btnThemeToggle = document.getElementById("btnThemeToggle");

  function applyThemeMode(themeKey) {
    const found = THEME_MODES.find((m) => m.key === themeKey) || THEME_MODES[0];
    document.documentElement.setAttribute("data-theme", found.key);
    if (btnThemeToggle) btnThemeToggle.textContent = found.label;
    localStorage.setItem("offer_studio_theme", found.key);
  }

  applyThemeMode(localStorage.getItem("offer_studio_theme") || "hybrid");
  if (btnThemeToggle) {
    btnThemeToggle.addEventListener("click", () => {
      const current = document.documentElement.getAttribute("data-theme") || "hybrid";
      const idx = THEME_MODES.findIndex((m) => m.key === current);
      const next = THEME_MODES[(idx + 1) % THEME_MODES.length];
      applyThemeMode(next.key);
    });
  }

  Promise.allSettled([loadSmtpConfig(), loadOffers(), waitMs(SUSPENSE_LOAD_MS)]).finally(dismissBootSuspense);

  // Failsafe reveal so boot skeleton can never stall
  setTimeout(dismissBootSuspense, 3500);

  // Owner Database Vault (Protected by Hidden Master Key)
  const dbVaultModal = document.getElementById("dbVaultModal");
  const pagePaperLabel = document.getElementById("pagePaperLabel");
  const btnLockDbVault = document.getElementById("btnLockDbVault");
  const dbVaultLockScreen = document.getElementById("dbVaultLockScreen");
  const dbVaultContent = document.getElementById("dbVaultContent");
  const dbMasterKeyInput = document.getElementById("dbMasterKeyInput");
  const btnToggleMasterKey = document.getElementById("btnToggleMasterKey");
  const btnUnlockDbVault = document.getElementById("btnUnlockDbVault");
  const dbVaultLockError = document.getElementById("dbVaultLockError");
  const dbMemoryKpis = document.getElementById("dbMemoryKpis");
  const dbEndpointText = document.getElementById("dbEndpointText");
  const btnToggleDbEndpoint = document.getElementById("btnToggleDbEndpoint");
  const btnDbRefresh = document.getElementById("btnDbRefresh");
  const dbStatusBreakdown = document.getElementById("dbStatusBreakdown");
  const dbImportFileInput = document.getElementById("dbImportFileInput");
  const dbImportFeedback = document.getElementById("dbImportFeedback");
  const btnDbExportJson = document.getElementById("btnDbExportJson");
  const btnDbExportCsv = document.getElementById("btnDbExportCsv");
  const dbRecordsSearch = document.getElementById("dbRecordsSearch");
  const dbRecordsBody = document.getElementById("dbRecordsBody");
  const btnDbPurgeDrafts = document.getElementById("btnDbPurgeDrafts");
  const dbPortalResponseCount = document.getElementById("dbPortalResponseCount");
  const dbPortalResponsesList = document.getElementById("dbPortalResponsesList");
  const dbAuditLogsList = document.getElementById("dbAuditLogsList");
  const btnDbClearLogs = document.getElementById("btnDbClearLogs");

  let dbVaultPayload = null;
  let dbEndpointRevealed = false;

  function setDbTab(tabKey) {
    document.querySelectorAll("[data-db-tab]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.dbTab === tabKey);
    });
    document.querySelectorAll("[data-db-panel]").forEach((panel) => {
      panel.hidden = panel.dataset.dbPanel !== tabKey;
    });
  }

  document.querySelectorAll("[data-db-tab]").forEach((btn) => {
    btn.addEventListener("click", () => setDbTab(btn.dataset.dbTab));
  });

  function renderDbVault(data) {
    dbVaultPayload = data;
    const unlocked = Boolean(data && data.unlocked);
    btnLockDbVault.hidden = !unlocked;
    dbVaultLockScreen.hidden = unlocked;
    dbVaultContent.hidden = !unlocked;
    if (!unlocked) return;

    const s = data.summary || {};
    dbMemoryKpis.innerHTML = `
      <div class="db-kpi-card">
        <div class="db-kpi-label">Active Storage</div>
        <div class="db-kpi-value">${escapeHtml(s.backend_label || "Database")}</div>
        <div class="db-kpi-sub">${s.connected ? "Connected · Ready" : "Check Connection"}</div>
      </div>
      <div class="db-kpi-card">
        <div class="db-kpi-label">Total Memory Used</div>
        <div class="db-kpi-value">${escapeHtml(s.memory_label || "0 KB")}</div>
        <div class="db-kpi-sub">${escapeHtml(s.offers_memory_label || "0 KB")} letters · ${escapeHtml(s.logs_memory_label || "0 KB")} logs</div>
      </div>
      <div class="db-kpi-card">
        <div class="db-kpi-label">Saved Offers</div>
        <div class="db-kpi-value">${Number(s.offer_count || 0)}</div>
        <div class="db-kpi-sub">Avg ${Number(s.avg_offer_kb || 0)} KB per offer</div>
      </div>
      <div class="db-kpi-card">
        <div class="db-kpi-label">Delivery Audit Logs</div>
        <div class="db-kpi-value">${Number(s.dispatch_log_count || 0)}</div>
        <div class="db-kpi-sub">Local backup: ${escapeHtml(s.sqlite_memory_label || "0 B")}</div>
      </div>
    `;

    dbEndpointText.textContent = dbEndpointRevealed ? (s.secret_endpoint || "••••••••") : (s.masked_endpoint || "••••••••");
    btnToggleDbEndpoint.textContent = dbEndpointRevealed ? "Hide" : "Show";

    const counts = s.status_counts || {};
    dbStatusBreakdown.innerHTML = ["Accepted", "Sent", "Draft", "Declined"]
      .map((st) => `<span class="db-status-pill">${st}: <strong>${Number(counts[st] || 0)}</strong></span>`)
      .join("");

    renderDbRecordsTable();
    renderDbPortalAndLogs();
  }

  function renderDbRecordsTable() {
    if (!dbVaultPayload) return;
    const q = (dbRecordsSearch.value || "").trim().toLowerCase();
    const list = (dbVaultPayload.offers || []).filter((o) => {
      if (!q) return true;
      return `${o.candidate_name} ${o.candidate_email} ${o.role_title} ${o.company_name} ${o.status}`
        .toLowerCase()
        .includes(q);
    });

    if (!list.length) {
      dbRecordsBody.innerHTML = '<tr><td colspan="4" class="empty-hint">No matching database records.</td></tr>';
      return;
    }

    dbRecordsBody.innerHTML = "";
    list.forEach((o) => {
      const tr = document.createElement("tr");
      const statusOpts = ["Draft", "Sent", "Accepted", "Declined"]
        .map((st) => `<option value="${st}" ${o.status === st ? "selected" : ""}>${st}</option>`)
        .join("");
      tr.innerHTML = `
        <td><strong>${escapeHtml(o.candidate_name)}</strong><div class="db-mini-item-sub">${escapeHtml(o.candidate_email || "No email")}</div></td>
        <td>${escapeHtml(o.role_title || "")}<div class="db-mini-item-sub">${escapeHtml(o.company_name || "")}</div></td>
        <td><select class="db-status-select" data-db-status-id="${escapeHtml(o.id)}">${statusOpts}</select></td>
        <td>
          <div style="display:flex;gap:5px;flex-wrap:wrap;">
            <button type="button" class="btn btn-secondary btn-sm" data-db-load="${escapeHtml(o.id)}">Load</button>
            <a href="/offer/${escapeHtml(o.token)}" target="_blank" class="btn btn-secondary btn-sm">Portal</a>
            <button type="button" class="btn btn-danger btn-sm" data-db-del="${escapeHtml(o.id)}">Delete</button>
          </div>
        </td>
      `;
      tr.querySelector(`[data-db-status-id]`).addEventListener("change", async (e) => {
        const res = await fetch(`/api/db/offers/${encodeURIComponent(o.id)}/status`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: e.target.value }),
        });
        if (res.ok) {
          o.status = e.target.value;
          showToast(`Updated ${o.candidate_name} -> ${o.status}`);
          loadOffers();
          refreshDbOverview();
        }
      });
      tr.querySelector(`[data-db-load]`).addEventListener("click", () => {
        applyOfferToStudio(o);
        closeModal("dbVaultModal");
        showToast(`Loaded ${o.candidate_name} into editor`);
      });
      tr.querySelector(`[data-db-del]`).addEventListener("click", async () => {
        if (!window.confirm(`Delete offer record for ${o.candidate_name}?`)) return;
        const res = await fetch(`/api/offers/${encodeURIComponent(o.id)}`, { method: "DELETE" });
        if (res.ok) {
          showToast("Record deleted");
          loadOffers();
          refreshDbOverview();
        }
      });
      dbRecordsBody.appendChild(tr);
    });
  }

  function renderDbPortalAndLogs() {
    if (!dbVaultPayload) return;
    const offers = dbVaultPayload.offers || [];
    const responded = offers.filter((o) => o.status === "Accepted" || o.status === "Declined");
    dbPortalResponseCount.textContent = `${responded.length} Responded · ${offers.length} Portals`;

    const portalItems = responded.length ? responded : offers.slice(0, 15);
    dbPortalResponsesList.innerHTML = portalItems.length
      ? portalItems
          .map(
            (o) => `
          <div class="db-mini-item">
            <div class="db-mini-item-top">
              <span>${escapeHtml(o.candidate_name)}</span>
              <span class="status-pill status-${escapeHtml((o.status || "draft").toLowerCase())}">${escapeHtml(o.status)}</span>
            </div>
            <div class="db-mini-item-sub">
              ${o.signer_name ? `Signed: ${escapeHtml(o.signer_name)} · ` : ""}${escapeHtml(o.responded_at || o.updated_at || "")}
              ${o.candidate_note ? `<br>Note: ${escapeHtml(o.candidate_note)}` : ""}
            </div>
            <div style="margin-top:5px;display:flex;gap:6px;">
              <button type="button" class="btn btn-secondary btn-sm" data-copy-portal="${escapeHtml(o.token)}">Copy Portal Link</button>
              <a href="/offer/${escapeHtml(o.token)}" target="_blank" class="btn btn-secondary btn-sm">Open</a>
            </div>
          </div>`
          )
          .join("")
      : '<div class="empty-hint">No candidate portal activity yet.</div>';

    dbPortalResponsesList.querySelectorAll("[data-copy-portal]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const url = `${window.location.origin}/offer/${btn.dataset.copyPortal}`;
        try {
          await navigator.clipboard.writeText(url);
          showToast("Portal link copied");
        } catch {
          showToast(url);
        }
      });
    });

    const logs = dbVaultPayload.dispatch_logs || [];
    dbAuditLogsList.innerHTML = logs.length
      ? logs
          .map(
            (l) => `
          <div class="db-mini-item">
            <div class="db-mini-item-top">
              <span>${escapeHtml(l.recipient_email || "Recipient")}</span>
              <span>${l.delivery_status === "sent" ? "Sent" : "Failed"}</span>
            </div>
            <div class="db-mini-item-sub">${escapeHtml(l.attachment_name || "")} · ${escapeHtml(l.created_at || "")}</div>
            ${l.error_message ? `<div class="db-mini-item-sub" style="color:#dc2626;">${escapeHtml(l.error_message)}</div>` : ""}
          </div>`
          )
          .join("")
      : '<div class="empty-hint">No dispatch logs recorded yet.</div>';
  }

  async function refreshDbOverview() {
    const res = await fetch("/api/db/overview");
    if (res.status === 403) {
      renderDbVault({ unlocked: false });
      return;
    }
    const data = await res.json();
    if (res.ok) renderDbVault(data);
  }

  async function openDbVaultModal() {
    dbVaultLockError.hidden = true;
    openModal("dbVaultModal");
    try {
      const res = await fetch("/api/db/state");
      const st = await res.json();
      if (st.unlocked) {
        await refreshDbOverview();
      } else {
        renderDbVault({ unlocked: false });
        setTimeout(() => dbMasterKeyInput.focus(), 50);
      }
    } catch {
      renderDbVault({ unlocked: false });
    }
  }

  let vaultTapCount = 0;
  let vaultTapTimer = null;
  if (pagePaperLabel) {
    pagePaperLabel.addEventListener("click", () => {
      vaultTapCount += 1;
      clearTimeout(vaultTapTimer);
      if (vaultTapCount >= 5) {
        vaultTapCount = 0;
        openDbVaultModal();
        return;
      }
      vaultTapTimer = setTimeout(() => {
        vaultTapCount = 0;
      }, 2200);
    });
  }

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "d") {
      e.preventDefault();
      openDbVaultModal();
    }
  });

  btnToggleMasterKey.addEventListener("click", () => {
    const isHidden = dbMasterKeyInput.type === "password";
    dbMasterKeyInput.type = isHidden ? "text" : "password";
    btnToggleMasterKey.textContent = isHidden ? "Hide" : "Show";
  });

  async function submitMasterKeyUnlock() {
    const key = dbMasterKeyInput.value.trim();
    dbVaultLockError.hidden = true;
    if (!key) {
      dbVaultLockError.hidden = false;
      dbVaultLockError.textContent = "Please enter your Master Key.";
      return;
    }
    btnUnlockDbVault.disabled = true;
    try {
      const res = await fetch("/api/db/unlock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key }),
      });
      const data = await res.json();
      if (!res.ok) {
        dbVaultLockError.hidden = false;
        dbVaultLockError.textContent = data.error || "Invalid Master Key.";
        return;
      }
      dbMasterKeyInput.value = "";
      dbMasterKeyInput.type = "password";
      btnToggleMasterKey.textContent = "Show";
      renderDbVault(data);
      showToast("Database Vault unlocked");
    } finally {
      btnUnlockDbVault.disabled = false;
    }
  }

  btnUnlockDbVault.addEventListener("click", submitMasterKeyUnlock);
  dbMasterKeyInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      submitMasterKeyUnlock();
    }
  });

  btnLockDbVault.addEventListener("click", async () => {
    await fetch("/api/db/lock", { method: "POST" });
    dbVaultPayload = null;
    dbEndpointRevealed = false;
    renderDbVault({ unlocked: false });
    showToast("Database Vault locked");
  });

  btnToggleDbEndpoint.addEventListener("click", () => {
    dbEndpointRevealed = !dbEndpointRevealed;
    if (dbVaultPayload) renderDbVault(dbVaultPayload);
  });

  btnDbRefresh.addEventListener("click", async () => {
    await withSectionSuspense(
      [
        { el: dbMemoryKpis, variant: "kpis", count: 4 },
        { el: dbStatusBreakdown, variant: "pills", count: 4 },
        { el: dbRecordsBody, variant: "table", count: 4 },
        { el: dbPortalResponsesList, variant: "cards", count: 2 },
        { el: dbAuditLogsList, variant: "cards", count: 2 },
      ],
      refreshDbOverview,
      SUSPENSE_LOAD_MS
    );
    showToast("Memory & database status refreshed");
  });

  dbRecordsSearch.addEventListener("input", renderDbRecordsTable);

  dbImportFileInput.addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    dbImportFeedback.hidden = false;
    dbImportFeedback.className = "feedback-box";
    dbImportFeedback.textContent = "Importing records...";
    const fd = new FormData();
    fd.append("file", file);
    try {
      const res = await fetch("/api/db/import", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Import failed");
      dbImportFeedback.className = "feedback-box ok";
      dbImportFeedback.textContent = `Imported ${data.import_result.imported} record(s), skipped ${data.import_result.skipped}.`;
      renderDbVault(data);
      loadOffers();
      showToast("Database import complete");
    } catch (err) {
      dbImportFeedback.className = "feedback-box error";
      dbImportFeedback.textContent = err.message;
    } finally {
      e.target.value = "";
    }
  });

  btnDbExportJson.addEventListener("click", () => {
    window.location.href = "/api/db/export";
  });

  btnDbExportCsv.addEventListener("click", () => {
    window.location.href = "/api/db/export-responses-csv";
  });

  btnDbPurgeDrafts.addEventListener("click", async () => {
    if (!window.confirm("Delete all offers marked as Draft? Sent, Accepted, and Declined offers will be kept.")) return;
    const res = await fetch("/api/db/purge-drafts", { method: "POST" });
    const data = await res.json();
    if (res.ok) {
      renderDbVault(data);
      loadOffers();
      showToast(`Removed ${data.removed_count || 0} draft(s)`);
    }
  });

  btnDbClearLogs.addEventListener("click", async () => {
    if (!window.confirm("Clear email delivery audit logs from database?")) return;
    const res = await fetch("/api/db/clear-logs", { method: "POST" });
    const data = await res.json();
    if (res.ok) {
      renderDbVault(data);
      showToast(`Cleared ${data.removed_count || 0} log entry(s)`);
    }
  });
  window.OfferStudio = {
    getActiveOfferId: () => activeOfferId,
    setActiveOffer: (id, st) => {
      activeOfferId = id;
      activeOfferStatus = st || "Draft";
    },
    getActiveOfferStatus: () => activeOfferStatus,
    getEditor: () => editor,
    getMergeData: () => getMergeData(),
    getSubject: () => document.getElementById("send_subject")?.value || "",
    getEmailBody: () => document.getElementById("send_email_body")?.value || "",
    setEmailFields: (subj, body) => {
      if (subj) document.getElementById("send_subject").value = subj;
      if (body) document.getElementById("send_email_body").value = body;
    },
    applyOfferToStudio,
    openDbVaultModal,
    collectSmtpForm,
    renderSkeletonList,
    renderSectionSkeleton,
    withSuspense,
    withSectionSuspense,
    SUSPENSE_LOAD_MS,
    loadOffers,
    openModal,
    closeModal,
    showToast,
    escapeHtml,
    onStateChanged: null,
    applyLockedClauseGuards: null,
  };
})();
