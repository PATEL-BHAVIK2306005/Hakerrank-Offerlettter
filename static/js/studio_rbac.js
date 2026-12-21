(() => {
  const S = () => window.OfferStudio || {};
  const esc = (v) => (S().escapeHtml ? S().escapeHtml(v) : String(v || ""));

  let currentUser = null;
  let perms = new Set();
  let allRoles = [];
  let allPermDefs = [];

  const roleBadge = document.getElementById("roleUserBadge");
  const btnNotifBell = document.getElementById("btnNotifBell");
  const notifBadgeCount = document.getElementById("notifBadgeCount");
  const notifPopover = document.getElementById("notifPopover");
  const notifPopoverList = document.getElementById("notifPopoverList");
  const btnRefreshNotifs = document.getElementById("btnRefreshNotifs");
  const btnOpenGovHub = document.getElementById("btnOpenGovHub");
  const btnSubmitApproval = document.getElementById("btnSubmitApproval");
  const btnCloneActiveOffer = document.getElementById("btnCloneActiveOffer");
  const btnInsertLockedClause = document.getElementById("btnInsertLockedClause");

  function hasPerm(p) {
    return perms.has(p);
  }

  function applyRolePermissionsToUI() {
    if (!currentUser) return;
    if (roleBadge) {
      const shortRole = (currentUser.role_name || currentUser.role_key || "User").replace(/\s*\([^)]*\)/g, "").trim();
      const campus = currentUser.campus_scope ? ` · ${currentUser.campus_scope}` : "";
      roleBadge.innerHTML = `<span class="role-user-dot" aria-hidden="true"></span>${esc(shortRole)}`;
      roleBadge.title = `Signed in as ${currentUser.username} · ${currentUser.role_name}${campus}`;
    }

    const hide = (id, allow) => {
      const el = document.getElementById(id);
      if (el) el.hidden = !allow;
    };

    hide("btnOpenSendModal", hasPerm("can_send_single"));
    hide("btnSidebarSend", hasPerm("can_send_single"));
    hide("btnOpenBulkModal", hasPerm("can_send_bulk"));
    hide("btnSmtpModal", hasPerm("can_manage_smtp"));
    hide("btnSaveDraft", hasPerm("can_draft_offers") || hasPerm("can_edit_locked_clauses"));
    hide("btnRibbonSaveWord", hasPerm("can_draft_offers") || hasPerm("can_edit_locked_clauses"));
    hide("btnSubmitApproval", hasPerm("can_submit_approval"));
    hide("btnCloneActiveOffer", hasPerm("can_draft_offers"));
    hide("btnInsertLockedClause", hasPerm("can_edit_locked_clauses"));
    hide("btnBulkApprovePending", hasPerm("can_approve_offers"));

    const editor = S().getEditor && S().getEditor();
    if (editor) {
      editor.contentEditable = hasPerm("can_draft_offers") ? "true" : "false";
    }

    // Gate Governance Hub tabs cleanly by role permissions
    document.querySelectorAll("[data-gov-tab]").forEach((tab) => {
      const t = tab.dataset.govTab;
      let allow = true;
      if (t === "approvals") allow = hasPerm("can_approve_offers") || hasPerm("can_manage_links") || hasPerm("can_view_offers");
      if (t === "team") allow = hasPerm("can_manage_users");
      if (t === "roles") allow = hasPerm("can_manage_roles");
      if (t === "analytics") allow = hasPerm("can_view_analytics") || hasPerm("can_view_audit") || hasPerm("can_view_payroll");
      if (t === "announcements" || t === "newsletter") allow = hasPerm("can_send_announcements");
      tab.hidden = !allow;
    });

    const superBox = document.getElementById("superAdminSecurityBox");
    if (superBox) superBox.hidden = !hasPerm("can_rotate_master_key");

    const payrollBtn = document.getElementById("btnExportPayrollCsv");
    if (payrollBtn) payrollBtn.hidden = !hasPerm("can_view_payroll");

    applyLockedClauseGuards();
  }

  function applyLockedClauseGuards() {
    const editor = S().getEditor && S().getEditor();
    if (!editor) return;
    const editable = hasPerm("can_edit_locked_clauses");
    editor.querySelectorAll('[data-locked="true"]').forEach((node) => {
      node.setAttribute("contenteditable", editable ? "true" : "false");
      node.classList.toggle("locked-clause-readonly", !editable);
      node.title = editable
        ? "Locked Legal/Compensation Clause (Editable by Legal/Admin)"
        : "Locked Clause — Read-Only for your role";
    });
  }

  async function refreshUserSession() {
    try {
      const res = await fetch("/api/me");
      if (!res.ok) return;
      const data = await res.json();
      currentUser = data.user;
      perms = new Set((data.user && data.user.permissions) || []);
      const n = (data.notifications && data.notifications.total) || 0;
      if (notifBadgeCount) {
        notifBadgeCount.textContent = String(n);
        notifBadgeCount.hidden = n <= 0;
      }
      renderNotificationFeed((data.notifications && data.notifications.items) || []);
      applyRolePermissionsToUI();
    } catch (_) {}
  }

  function renderNotificationFeed(items) {
    if (!notifPopoverList) return;
    if (!items.length) {
      notifPopoverList.innerHTML = '<div class="empty-hint">All caught up — no pending notifications.</div>';
      return;
    }
    notifPopoverList.innerHTML = "";
    items.forEach((it) => {
      const div = document.createElement("div");
      div.className = "notif-item";
      div.innerHTML = `
        <div class="notif-item-top">
          <span>${esc(it.title)}</span>
          <span class="notif-item-pill">${esc(it.badge || "Info")}</span>
        </div>
        <div class="notif-item-sub">${esc(it.subtitle || "")}</div>
        ${it.time ? `<div class="notif-item-time">${esc(it.time)}</div>` : ""}
      `;
      div.addEventListener("click", () => {
        if (notifPopover) notifPopover.hidden = true;
        S().openModal("govHubModal");
        setGovTab(it.tab || "approvals");
      });
      notifPopoverList.appendChild(div);
    });
  }

  function setGovTab(tabKey) {
    document.querySelectorAll("[data-gov-tab]").forEach((b) => {
      b.classList.toggle("active", b.dataset.govTab === tabKey);
    });
    document.querySelectorAll("[data-gov-panel]").forEach((p) => {
      p.hidden = p.dataset.govPanel !== tabKey;
    });

    const slotMap = {
      approvals: [
        { el: document.getElementById("approvalQueueList"), variant: "cards", count: 4 },
      ],
      templates: [
        { el: document.getElementById("cloudTemplatesList"), variant: "cards", count: 4 },
      ],
      team: [
        { el: document.getElementById("teamUsersList"), variant: "cards", count: 3 },
        { el: document.getElementById("passwordRequestsList"), variant: "cards", count: 3 },
      ],
      roles: [
        { el: document.getElementById("customRolePermsGrid"), variant: "checklist", count: 8 },
        { el: document.getElementById("rolesDirectoryList"), variant: "cards", count: 4 },
      ],
      analytics: [
        { el: document.getElementById("analyticsKpiGrid"), variant: "kpis", count: 4 },
        { el: document.getElementById("analyticsEventsList"), variant: "cards", count: 3 },
        { el: document.getElementById("securityAuditList"), variant: "cards", count: 3 },
      ],
      announcements: [
        { el: document.getElementById("annSendLogList"), variant: "cards", count: 2 },
      ],
      newsletter: [
        { el: document.getElementById("nlSendLogList"), variant: "cards", count: 2 },
      ],
      security: [
        { el: document.getElementById("twoFaAccountBox"), variant: "cards", count: 1 },
        { el: document.getElementById("activeSessionsList"), variant: "cards", count: 2 },
        { el: document.getElementById("recycleBinList"), variant: "cards", count: 3 },
      ],
    };

    const loaders = {
      approvals: loadApprovalsTab,
      templates: loadTemplatesTab,
      team: loadTeamTab,
      roles: loadRolesTab,
      analytics: loadAnalyticsTab,
      announcements: () => window.OfferStudioAnnouncements?.loadTab("announcements"),
      newsletter: () => window.OfferStudioAnnouncements?.loadTab("newsletter"),
      security: loadSecurityTab,
    };

    const fn = loaders[tabKey];
    if (!fn) return;
    if (S().withSectionSuspense && slotMap[tabKey]) {
      S().withSectionSuspense(slotMap[tabKey], fn, S().SUSPENSE_LOAD_MS || 2000);
    } else {
      fn();
    }
  }

  document.querySelectorAll("[data-gov-tab]").forEach((b) => {
    b.addEventListener("click", () => setGovTab(b.dataset.govTab));
  });

  if (btnOpenGovHub) {
    btnOpenGovHub.addEventListener("click", () => {
      if (notifPopover) notifPopover.hidden = true;
      S().openModal("govHubModal");
      setGovTab("approvals");
    });
  }
  if (btnNotifBell && notifPopover) {
    btnNotifBell.addEventListener("click", async (e) => {
      e.stopPropagation();
      const willOpen = notifPopover.hidden;
      notifPopover.hidden = !willOpen;
      if (willOpen) {
        if (S().withSuspense && notifPopoverList) {
          await S().withSuspense(notifPopoverList, refreshUserSession, S().SUSPENSE_LOAD_MS || 2000);
        } else {
          await refreshUserSession();
        }
      }
    });
    notifPopover.addEventListener("click", (e) => e.stopPropagation());
    document.addEventListener("click", () => {
      if (!notifPopover.hidden) notifPopover.hidden = true;
    });
  }
  if (btnRefreshNotifs) {
    btnRefreshNotifs.addEventListener("click", (e) => {
      e.stopPropagation();
      refreshUserSession();
    });
  }

  // Insert Locked Legal / Salary Clause
  if (btnInsertLockedClause) {
    btnInsertLockedClause.addEventListener("click", () => {
      const editor = S().getEditor();
      if (!editor) return;
      const block = `
        <div data-locked="true" class="locked-clause-block" style="border-left: 3px solid #068932; background: #f8fafc; padding: 10px 12px; margin: 10px 0;">
          <strong>Compensation &amp; Compliance Terms (Locked):</strong><br>
          Compensation of <strong>{{salary}}</strong> is subject to standard confidentiality, IP assignment, and background verification policies of {{company_name}}.
        </div><p><br></p>`;
      editor.focus();
      document.execCommand("insertHTML", false, block);
      applyLockedClauseGuards();
      S().showToast("Inserted locked clause (read-only for Advocates)");
    });
  }

  // Submit active document for Approval
  if (btnSubmitApproval) {
    btnSubmitApproval.addEventListener("click", async () => {
      let oid = S().getActiveOfferId();
      if (!oid) {
        const mergeData = S().getMergeData();
        const saveRes = await fetch("/api/offers", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            template_html: S().getEditor().innerHTML,
            merge_data: mergeData,
            subject: S().getSubject(),
            status: "Draft",
          }),
        });
        const saveData = await saveRes.json();
        if (!saveRes.ok) {
          S().showToast(saveData.error || "Could not save draft first");
          return;
        }
        oid = saveData.offer.id;
        S().setActiveOffer(oid, saveData.offer.status);
      }
      const res = await fetch(`/api/offers/${encodeURIComponent(oid)}/submit`, { method: "POST" });
      const data = await res.json();
      if (!res.ok) {
        S().showToast(data.error || "Submit failed");
        return;
      }
      S().setActiveOffer(oid, data.offer.status);
      S().loadOffers();
      refreshUserSession();
      S().showToast("Submitted for Approval");
    });
  }

  // Clone Active Offer into new Draft
  if (btnCloneActiveOffer) {
    btnCloneActiveOffer.addEventListener("click", async () => {
      const oid = S().getActiveOfferId();
      if (!oid) {
        S().showToast("Save or Load an offer first to clone it");
        return;
      }
      const res = await fetch(`/api/offers/${encodeURIComponent(oid)}/clone`, { method: "POST" });
      const data = await res.json();
      if (!res.ok) {
        S().showToast(data.error || "Clone failed");
        return;
      }
      S().applyOfferToStudio(data.offer);
      S().loadOffers();
      S().showToast("Cloned into a fresh Draft");
    });
  }

  // Tab 1: Approvals & Link Controls (Search, Filter, Bulk Approve, Soft Delete, 2s Suspense)
  let cachedApprovalsOffers = [];

  function renderApprovalsList() {
    const box = document.getElementById("approvalQueueList");
    const q = (document.getElementById("approvalSearchInput")?.value || "").trim().toLowerCase();
    const stFilter = document.getElementById("approvalStatusFilter")?.value || "all";

    const filtered = cachedApprovalsOffers.filter((o) => {
      if (stFilter !== "all" && (o.status || "Draft") !== stFilter) return false;
      if (!q) return true;
      return `${o.candidate_name} ${o.candidate_email} ${o.institution} ${o.role_title} ${o.created_by} ${o.status}`
        .toLowerCase()
        .includes(q);
    });

    if (!filtered.length) {
      box.innerHTML = '<div class="empty-hint">No matching offers found.</div>';
      return;
    }

    const order = { "Pending Approval": 0, "Needs Revision": 1, Draft: 2, Approved: 3, Sent: 4, Accepted: 5, Declined: 6, Revoked: 7 };
    filtered.sort((a, b) => (order[a.status] ?? 9) - (order[b.status] ?? 9));

    box.innerHTML = "";
    filtered.forEach((o) => {
      const card = document.createElement("div");
      card.className = "db-mini-item";
      card.innerHTML = `
        <div class="db-mini-item-top">
          <span>${esc(o.candidate_name)} · <small>${esc(o.role_title)}</small></span>
          <span class="status-pill status-${esc((o.status || "draft").toLowerCase().replace(/\s+/g, "-"))}">${esc(o.status)}</span>
        </div>
        <div class="db-mini-item-sub">
          ${esc(o.candidate_email || "No email")} · Institution: ${esc(o.institution || "N/A")} · By: ${esc(o.created_by || "studio")}
          ${o.review_note ? `<br><strong>Reviewer Note:</strong> ${esc(o.review_note)}` : ""}
          ${o.expires_at ? ` · Expires: ${esc(o.expires_at)}` : ""}
          ${o.is_revoked ? ' · <strong style="color:#fca5a5;">REVOKED</strong>' : ""}
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:6px;">
          <button type="button" class="btn btn-secondary btn-sm js-ap-load">Load</button>
          <a href="/verify/${esc(o.token)}" target="_blank" class="btn btn-secondary btn-sm">Verify Link</a>
          ${hasPerm("can_approve_offers") ? `
            <button type="button" class="btn btn-primary btn-sm js-ap-approve">Approve</button>
            <button type="button" class="btn btn-danger btn-sm js-ap-reject">Request Changes</button>` : ""}
          ${hasPerm("can_manage_links") ? `
            <button type="button" class="btn btn-secondary btn-sm js-ap-exp">Set Expiry</button>
            <button type="button" class="btn btn-secondary btn-sm js-ap-revoke">${o.is_revoked ? "Reactivate" : "Revoke"}</button>` : ""}
          ${hasPerm("can_soft_delete") ? `
            <button type="button" class="btn btn-danger btn-sm js-ap-del">Recycle Bin</button>` : ""}
        </div>
      `;
      card.querySelector(".js-ap-load").addEventListener("click", () => {
        S().applyOfferToStudio(o);
        S().closeModal("govHubModal");
      });
      const appBtn = card.querySelector(".js-ap-approve");
      if (appBtn) {
        appBtn.addEventListener("click", async () => {
          const r = await fetch(`/api/offers/${encodeURIComponent(o.id)}/review`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ decision: "approve", note: "Approved for dispatch" }),
          });
          if (r.ok) {
            S().showToast(`Approved ${o.candidate_name}`);
            loadApprovalsTab();
            S().loadOffers();
            refreshUserSession();
          }
        });
      }
      const rejBtn = card.querySelector(".js-ap-reject");
      if (rejBtn) {
        rejBtn.addEventListener("click", async () => {
          const note = window.prompt("Enter revision note for Advocate:", "Please verify compensation & institution name.");
          if (note === null) return;
          const r = await fetch(`/api/offers/${encodeURIComponent(o.id)}/review`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ decision: "reject", note }),
          });
          if (r.ok) {
            S().showToast("Sent back for revision");
            loadApprovalsTab();
            S().loadOffers();
            refreshUserSession();
          }
        });
      }
      const expBtn = card.querySelector(".js-ap-exp");
      if (expBtn) {
        expBtn.addEventListener("click", async () => {
          const d = window.prompt("Enter portal link expiry date (YYYY-MM-DD), blank to clear:", (o.expires_at || "").slice(0, 10));
          if (d === null) return;
          const r = await fetch(`/api/offers/${encodeURIComponent(o.id)}/link`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ expires_at: d.trim() }),
          });
          if (r.ok) {
            S().showToast("Portal expiry updated");
            loadApprovalsTab();
          }
        });
      }
      const revBtn = card.querySelector(".js-ap-revoke");
      if (revBtn) {
        revBtn.addEventListener("click", async () => {
          const r = await fetch(`/api/offers/${encodeURIComponent(o.id)}/link`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ is_revoked: !o.is_revoked }),
          });
          if (r.ok) {
            S().showToast(!o.is_revoked ? "Link revoked" : "Link reactivated");
            loadApprovalsTab();
            S().loadOffers();
          }
        });
      }
      const delBtn = card.querySelector(".js-ap-del");
      if (delBtn) {
        delBtn.addEventListener("click", async () => {
          if (!window.confirm(`Move ${o.candidate_name} to Recycle Bin (30-day restore)?`)) return;
          const r = await fetch(`/api/offers/${encodeURIComponent(o.id)}`, { method: "DELETE" });
          if (r.ok) {
            S().showToast("Moved to Recycle Bin");
            loadApprovalsTab();
            S().loadOffers();
          }
        });
      }
      box.appendChild(card);
    });
  }

  async function loadApprovalsTab() {
    const res = await fetch("/api/offers");
    const data = await res.json();
    cachedApprovalsOffers = data.offers || [];
    renderApprovalsList();
  }

  document.getElementById("approvalSearchInput")?.addEventListener("input", renderApprovalsList);
  document.getElementById("approvalStatusFilter")?.addEventListener("change", renderApprovalsList);
  document.getElementById("btnRefreshApprovals")?.addEventListener("click", () => {
    const box = document.getElementById("approvalQueueList");
    if (S().withSuspense && box) {
      S().withSuspense(box, loadApprovalsTab, S().SUSPENSE_LOAD_MS || 2000);
    } else {
      loadApprovalsTab();
    }
  });
  document.getElementById("btnBulkApprovePending")?.addEventListener("click", async () => {
    const pending = cachedApprovalsOffers.filter((o) => o.status === "Pending Approval");
    if (!pending.length) {
      S().showToast("No offers waiting in Pending Approval");
      return;
    }
    if (!window.confirm(`Approve all ${pending.length} pending offer(s)?`)) return;
    let ok = 0;
    for (const o of pending) {
      const r = await fetch(`/api/offers/${encodeURIComponent(o.id)}/review`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision: "approve", note: "Bulk approved" }),
      });
      if (r.ok) ok += 1;
    }
    loadApprovalsTab();
    S().loadOffers();
    refreshUserSession();
    S().showToast(`Approved ${ok} offer(s)`);
  });

  // Tab 2: Shared Cloud Templates (Search, Filter, Preview, Duplicate, Lock/Unlock, Import/Export)
  let cachedCloudTemplates = [];

  function formatPrettyTime(raw) {
    if (!raw) return "";
    return String(raw).replace("T", " ").slice(0, 16) + (String(raw).includes("T") ? " UTC" : "");
  }

  function renderCloudTemplatesList() {
    const box = document.getElementById("cloudTemplatesList");
    const q = (document.getElementById("tplSearchInput")?.value || "").trim().toLowerCase();
    const cat = document.getElementById("tplFilterCategory")?.value || "all";
    const filtered = cachedCloudTemplates.filter((t) => {
      if (cat !== "all" && (t.category || "general") !== cat) return false;
      if (!q) return true;
      return `${t.name} ${t.category} ${t.created_by}`.toLowerCase().includes(q);
    });
    box.innerHTML = filtered.length ? "" : '<div class="empty-hint">No matching cloud templates found.</div>';

    filtered.forEach((t) => {
      const item = document.createElement("div");
      item.className = "db-mini-item";
      const badgeCls = t.is_locked ? "tpl-badge-lock" : "tpl-badge-open";
      item.innerHTML = `
        <div class="db-mini-item-top">
          <span>${esc(t.name)} <small style="color:#6ee7b7;">(${esc(t.category || "general")})</small></span>
          <span class="${badgeCls}">${t.is_locked ? "🔒 Locked" : "Editable"}</span>
        </div>
        <div class="db-mini-item-sub">By ${esc(t.created_by || "team")} · ${esc(formatPrettyTime(t.updated_at))}</div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;">
          <button type="button" class="btn btn-primary btn-sm js-tpl-use">Use Template</button>
          <button type="button" class="btn btn-secondary btn-sm js-tpl-preview">Preview</button>
          ${hasPerm("can_manage_templates") ? `
            <button type="button" class="btn btn-secondary btn-sm js-tpl-dup">Duplicate</button>
            <button type="button" class="btn btn-secondary btn-sm js-tpl-update">Update HTML</button>
            <button type="button" class="btn btn-secondary btn-sm js-tpl-lock">${t.is_locked ? "Unlock" : "Lock"}</button>
            <button type="button" class="btn btn-secondary btn-sm js-tpl-export">Export</button>
            <button type="button" class="btn btn-danger btn-sm js-tpl-del">Delete</button>` : ""}
        </div>
      `;

      item.querySelector(".js-tpl-use").addEventListener("click", () => {
        if (hasPerm("can_draft_offers") || hasPerm("can_manage_templates")) {
          S().getEditor().innerHTML = t.template_html || "";
          S().setEmailFields(t.default_subject, t.default_email_body);
          applyLockedClauseGuards();
          S().closeModal("govHubModal");
          S().showToast(`Loaded template: ${t.name}`);
        } else {
          S().showToast("Your role cannot edit documents; use Preview instead");
        }
      });

      item.querySelector(".js-tpl-preview").addEventListener("click", () => {
        const pane = document.getElementById("tplPreviewPane");
        const wrap = pane.closest(".tpl-split-wrap");
        document.getElementById("tplPreviewTitle").textContent = t.name;
        document.getElementById("tplPreviewMeta").textContent = `Subject: ${t.default_subject || "Offer Letter"} · Category: ${t.category || "general"}`;
        document.getElementById("tplPreviewHtml").innerHTML = t.template_html || "<p>(Empty template)</p>";
        pane.hidden = false;
        if (wrap) wrap.classList.add("has-preview");
      });

      const dupBtn = item.querySelector(".js-tpl-dup");
      if (dupBtn) {
        dupBtn.addEventListener("click", async () => {
          const r = await fetch("/api/templates", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              name: `${t.name} (Copy)`,
              category: t.category || "general",
              is_locked: false,
              template_html: t.template_html || "",
              default_subject: t.default_subject || "",
              default_email_body: t.default_email_body || "",
              default_merge_data: t.default_merge_data || {},
            }),
          });
          if (r.ok) {
            loadTemplatesTab();
            S().showToast(`Duplicated "${t.name}"`);
          }
        });
      }

      const updBtn = item.querySelector(".js-tpl-update");
      if (updBtn) {
        updBtn.addEventListener("click", async () => {
          if (!window.confirm(`Overwrite "${t.name}" with the current Word editor document?`)) return;
          const r = await fetch("/api/templates", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              slug: t.slug,
              name: t.name,
              category: t.category || "general",
              is_locked: t.is_locked,
              template_html: S().getEditor().innerHTML,
              default_subject: S().getSubject(),
              default_email_body: S().getEmailBody(),
              default_merge_data: S().getMergeData(),
            }),
          });
          if (r.ok) {
            loadTemplatesTab();
            S().showToast(`Updated "${t.name}"`);
          }
        });
      }

      const lockBtn = item.querySelector(".js-tpl-lock");
      if (lockBtn) {
        lockBtn.addEventListener("click", async () => {
          const r = await fetch("/api/templates", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ...t, is_locked: !t.is_locked }),
          });
          if (r.ok) {
            loadTemplatesTab();
            S().showToast(!t.is_locked ? `Locked "${t.name}"` : `Unlocked "${t.name}"`);
          }
        });
      }

      const expBtn = item.querySelector(".js-tpl-export");
      if (expBtn) {
        expBtn.addEventListener("click", () => {
          const blob = new Blob([JSON.stringify(t, null, 2)], { type: "application/json" });
          const a = document.createElement("a");
          a.href = URL.createObjectURL(blob);
          a.download = `${t.slug || "template"}.json`;
          document.body.appendChild(a);
          a.click();
          a.remove();
        });
      }

      const delBtn = item.querySelector(".js-tpl-del");
      if (delBtn) {
        delBtn.addEventListener("click", async () => {
          await fetch(`/api/templates/${encodeURIComponent(t.slug)}`, { method: "DELETE" });
          loadTemplatesTab();
          S().showToast("Template removed");
        });
      }
      box.appendChild(item);
    });
  }

  async function loadTemplatesTab() {
    const res = await fetch("/api/templates");
    const data = await res.json();
    cachedCloudTemplates = data.templates || [];
    renderCloudTemplatesList();
  }

  document.getElementById("tplSearchInput")?.addEventListener("input", renderCloudTemplatesList);
  document.getElementById("tplFilterCategory")?.addEventListener("change", renderCloudTemplatesList);
  document.getElementById("btnCloseTplPreview")?.addEventListener("click", () => {
    const pane = document.getElementById("tplPreviewPane");
    const wrap = pane.closest(".tpl-split-wrap");
    pane.hidden = true;
    if (wrap) wrap.classList.remove("has-preview");
  });

  document.getElementById("btnExportAllTemplates")?.addEventListener("click", () => {
    const blob = new Blob([JSON.stringify({ templates: cachedCloudTemplates }, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "OfferLetter_Cloud_Templates.json";
    document.body.appendChild(a);
    a.click();
    a.remove();
  });

  document.getElementById("tplImportJsonInput")?.addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text());
      const items = Array.isArray(parsed) ? parsed : (parsed.templates || [parsed]);
      let okCount = 0;
      for (const tpl of items) {
        if (!tpl || !tpl.name) continue;
        const r = await fetch("/api/templates", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(tpl),
        });
        if (r.ok) okCount += 1;
      }
      loadTemplatesTab();
      S().showToast(`Imported ${okCount} template(s)`);
    } catch (_) {
      S().showToast("Invalid template JSON file");
    } finally {
      e.target.value = "";
    }
  });

  document.getElementById("btnSaveCloudTemplate")?.addEventListener("click", async () => {
    const name = document.getElementById("tplSaveName").value.trim();
    if (!name) {
      S().showToast("Enter a template name first");
      return;
    }
    const res = await fetch("/api/templates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name,
        category: document.getElementById("tplSaveCategory").value,
        is_locked: document.getElementById("tplSaveLocked").checked,
        template_html: S().getEditor().innerHTML,
        default_subject: S().getSubject(),
        default_email_body: S().getEmailBody(),
        default_merge_data: S().getMergeData(),
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      S().showToast(data.error || "Could not save template");
      return;
    }
    document.getElementById("tplSaveName").value = "";
    loadTemplatesTab();
    S().showToast("Saved to Cloud Templates");
  });

  // Add Document Drawer (.docx / .html / .txt / compose -> Cloud Template, Editor, or Candidate Draft)
  const addDocDrawer = document.getElementById("tplAddDocDrawer");
  const addDocTitle = document.getElementById("addDocTitleInput");
  const addDocCat = document.getElementById("addDocCategorySelect");
  const addDocSubject = document.getElementById("addDocSubjectInput");
  const addDocContent = document.getElementById("addDocContentInput");
  const addDocCandName = document.getElementById("addDocCandNameInput");
  const addDocCandEmail = document.getElementById("addDocCandEmailInput");

  function normalizeDocHtml(raw) {
    const val = (raw || "").trim();
    if (!val) return "";
    if (/<[a-z][\s\S]*>/i.test(val)) return val;
    return val
      .split(/\n{2,}/)
      .map((para) => `<p>${esc(para).replace(/\n/g, "<br>")}</p>`)
      .join("");
  }

  document.getElementById("btnToggleAddDocDrawer")?.addEventListener("click", () => {
    if (addDocDrawer) addDocDrawer.hidden = !addDocDrawer.hidden;
  });
  document.getElementById("btnCloseAddDocDrawer")?.addEventListener("click", () => {
    if (addDocDrawer) addDocDrawer.hidden = true;
  });

  document.getElementById("btnAddDocUseEditor")?.addEventListener("click", () => {
    if (addDocContent) addDocContent.value = S().getEditor().innerHTML;
    if (addDocSubject && !addDocSubject.value) addDocSubject.value = S().getSubject();
    S().showToast("Loaded HTML from current editor");
  });

  document.getElementById("addDocFileInput")?.addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    if (!addDocTitle.value.trim()) {
      addDocTitle.value = file.name.replace(/\.[^.]+$/, "");
    }
    try {
      if (file.name.toLowerCase().endsWith(".docx")) {
        const fd = new FormData();
        fd.append("file", file);
        const res = await fetch("/api/import-docx", { method: "POST", body: fd });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Could not parse .docx");
        addDocContent.value = data.html || "";
      } else {
        addDocContent.value = await file.text();
      }
      S().showToast(`Loaded "${file.name}"`);
    } catch (err) {
      S().showToast(err.message);
    } finally {
      e.target.value = "";
    }
  });

  document.getElementById("btnAddDocAsTemplate")?.addEventListener("click", async () => {
    const name = (addDocTitle.value || "").trim();
    const html = normalizeDocHtml(addDocContent.value);
    if (!name || !html) {
      S().showToast("Enter document title and content first");
      return;
    }
    const res = await fetch("/api/templates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name,
        category: addDocCat.value,
        template_html: html,
        default_subject: addDocSubject.value.trim() || `Offer Letter - ${name}`,
        default_email_body: S().getEmailBody(),
        default_merge_data: S().getMergeData(),
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      S().showToast(data.error || "Could not save document template");
      return;
    }
    addDocDrawer.hidden = true;
    addDocTitle.value = "";
    addDocContent.value = "";
    loadTemplatesTab();
    S().showToast(`Added "${name}" to Cloud Templates`);
  });

  document.getElementById("btnAddDocOpenEditor")?.addEventListener("click", () => {
    const html = normalizeDocHtml(addDocContent.value);
    if (!html) {
      S().showToast("Paste or upload document content first");
      return;
    }
    if (!hasPerm("can_draft_offers") && !hasPerm("can_manage_templates")) {
      S().showToast("Your role does not have edit permission");
      return;
    }
    S().getEditor().innerHTML = html;
    if (addDocSubject.value.trim()) S().setEmailFields(addDocSubject.value.trim(), "");
    applyLockedClauseGuards();
    addDocDrawer.hidden = true;
    S().closeModal("govHubModal");
    S().showToast("Document opened in Word Editor");
  });

  document.getElementById("btnAddDocAsOffer")?.addEventListener("click", async () => {
    const html = normalizeDocHtml(addDocContent.value);
    if (!html) {
      S().showToast("Paste or upload document content first");
      return;
    }
    const md = { ...S().getMergeData() };
    if (addDocCandName.value.trim()) md.candidate_name = addDocCandName.value.trim();
    if (addDocCandEmail.value.trim()) md.candidate_email = addDocCandEmail.value.trim();
    const res = await fetch("/api/offers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        template_html: html,
        merge_data: md,
        subject: addDocSubject.value.trim() || S().getSubject(),
        status: "Draft",
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      S().showToast(data.error || "Could not save candidate draft");
      return;
    }
    S().loadOffers();
    addDocDrawer.hidden = true;
    S().showToast(`Added candidate draft for ${data.offer.candidate_name}`);
  });

  // Tab 4: Team Users & Password Requests
  async function loadRolesMetadata() {
    const res = await fetch("/api/roles");
    if (!res.ok) return;
    const data = await res.json();
    allRoles = data.roles || [];
    allPermDefs = data.all_permissions || [];
    const optionsHtml = allRoles
      .map((r) => `<option value="${esc(r.role_key)}">${esc(r.display_name)}</option>`)
      .join("");
    const sel = document.getElementById("newUserRoleSelect");
    if (sel) sel.innerHTML = optionsHtml;
    const detailSel = document.getElementById("detailUserRole");
    if (detailSel) detailSel.innerHTML = optionsHtml;
  }

  async function loadTeamTab() {
    const usersEl = document.getElementById("teamUsersList");
    const reqsEl = document.getElementById("passwordRequestsList");
    try {
      await loadRolesMetadata();
      const res = await fetch("/api/users");
      const data = await res.json();
      if (!res.ok) {
        const msg = `<div class="empty-hint">${esc(data.error || "Permission required or could not load users.")}</div>`;
        usersEl.innerHTML = msg;
        reqsEl.innerHTML = msg;
        return;
      }

      const usersListData = data.users || [];
      usersEl.innerHTML = usersListData.length ? "" : '<div class="empty-hint">No team users added yet.</div>';
      usersListData.forEach((u) => {
        const uCard = document.createElement("div");
        uCard.className = "db-mini-item";
        uCard.innerHTML = `
          <div class="db-mini-item-top">
            <span>${esc(u.username)} <small>(${esc(u.role_key)})</small></span>
            <span>${esc(u.status)}</span>
          </div>
          <div class="db-mini-item-sub">${esc(u.email || "No email")} ${u.campus_scope ? `· Campus: ${esc(u.campus_scope)}` : ""}</div>
          <div style="display:flex;gap:5px;flex-wrap:wrap;margin-top:6px;">
            <button type="button" class="btn btn-primary btn-sm js-u-view">View User</button>
            <button type="button" class="btn btn-secondary btn-sm js-u-resend">Resend Email</button>
            <button type="button" class="btn btn-secondary btn-sm js-u-reset">Reset &amp; Email Password</button>
            <button type="button" class="btn btn-secondary btn-sm js-u-toggle">${u.status === "active" ? "Disable" : "Enable"}</button>
          </div>
        `;
        uCard.querySelector(".js-u-view").addEventListener("click", () => {
          openUserDetailCard(u);
        });
        uCard.querySelector(".js-u-resend").addEventListener("click", (ev) => {
          resendEmailToUser(u, ev.currentTarget);
        });
        uCard.querySelector(".js-u-reset").addEventListener("click", async () => {
          const newPwd = window.prompt(`Enter temporary password to email to ${u.username} (${u.email || "no email"}):`);
          if (!newPwd || newPwd.length < 6) return;
          const smtpCfg = S().collectSmtpForm ? S().collectSmtpForm(false) : {};
          const r = await fetch("/api/users", {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ username: u.username, new_password: newPwd, must_change_password: true, smtp: smtpCfg }),
          });
          const rd = await r.json();
          if (!r.ok) {
            S().showToast(rd.error || "Could not reset password");
            return;
          }
          S().showToast(
            rd.email_sent
              ? `New password emailed to ${u.email}`
              : `Password updated (${rd.email_note || "configure SMTP"})`
          );
        });
        uCard.querySelector(".js-u-toggle").addEventListener("click", async () => {
          const nextStatus = u.status === "active" ? "disabled" : "active";
          const r = await fetch("/api/users", {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ username: u.username, status: nextStatus }),
          });
          if (r.ok) {
            loadTeamTab();
            S().showToast(`${u.username} -> ${nextStatus}`);
          }
        });
        usersEl.appendChild(uCard);
      });

      const reqs = data.requests || [];
      reqsEl.innerHTML = reqs.length ? "" : '<div class="empty-hint">No pending activation or reset requests.</div>';
      reqs.forEach((rq) => {
        const card = document.createElement("div");
        card.className = "db-mini-item";
        const isPending = rq.status === "Pending";
        card.innerHTML = `
          <div class="db-mini-item-top">
            <span>${rq.request_type === "forgot_password" ? "Forgot Password" : "Activation"}: ${esc(rq.username)}</span>
            <span>${esc(rq.status)}</span>
          </div>
          <div class="db-mini-item-sub">${esc(rq.email)} · Role: ${esc(rq.requested_role)} ${rq.campus_scope ? `· ${esc(rq.campus_scope)}` : ""}</div>
          ${isPending ? `
            <div style="display:flex;gap:5px;flex-wrap:wrap;margin-top:6px;">
              <button type="button" class="btn btn-primary btn-sm js-req-link">Send Set-Password Link</button>
              ${rq.request_type === "forgot_password" ? `<button type="button" class="btn btn-secondary btn-sm js-req-temp">Set Temp Password &amp; Dispatch</button>` : ""}
              <button type="button" class="btn btn-danger btn-sm js-req-rej">Reject</button>
            </div>` : ""}
        `;
        const linkBtn = card.querySelector(".js-req-link");
        if (linkBtn) {
          linkBtn.addEventListener("click", async () => {
            const smtpCfg = S().collectSmtpForm ? S().collectSmtpForm(false) : {};
            const r = await fetch(`/api/users/requests/${encodeURIComponent(rq.id)}/approve`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ role_key: rq.requested_role, smtp: smtpCfg }),
            });
            const rd = await r.json();
            if (r.ok) {
              if (rd.set_url) {
                try {
                  await navigator.clipboard.writeText(rd.set_url);
                } catch (_) {}
                window.alert(
                  (rd.email_sent ? "Setup email sent! " : `Email not sent (${rd.email_note || "configure Email Setup"}) — copy & share this 48h setup link:\n\n`) + rd.set_url
                );
              }
              loadTeamTab();
              refreshUserSession();
            } else {
              S().showToast(rd.error || "Failed to approve request");
            }
          });
        }
        const tempBtn = card.querySelector(".js-req-temp");
        if (tempBtn) {
          tempBtn.addEventListener("click", async () => {
            const pwd = window.prompt(`Enter new temporary password for ${rq.username} (user sets permanent password upon login):`);
            if (!pwd || pwd.length < 6) return;
            const smtpCfg = S().collectSmtpForm ? S().collectSmtpForm(false) : {};
            const r = await fetch(`/api/users/requests/${encodeURIComponent(rq.id)}/approve`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ temp_password: pwd, smtp: smtpCfg }),
            });
            const rd = await r.json();
            if (r.ok) {
              S().showToast(rd.email_sent ? "New password emailed to user" : `Temp password set (email error: ${rd.email_note || "configure SMTP"})`);
              loadTeamTab();
              refreshUserSession();
            }
          });
        }
        const rejBtn = card.querySelector(".js-req-rej");
        if (rejBtn) {
          rejBtn.addEventListener("click", async () => {
            await fetch(`/api/users/requests/${encodeURIComponent(rq.id)}/reject`, { method: "POST" });
            loadTeamTab();
            refreshUserSession();
          });
        }
        reqsEl.appendChild(card);
      });
    } catch (err) {
      const errMsg = `<div class="empty-hint">Error loading team: ${esc(err.message)}</div>`;
      if (usersEl) usersEl.innerHTML = errMsg;
      if (reqsEl) reqsEl.innerHTML = errMsg;
    }
  }

  let selectedDetailUser = null;

  function openUserDetailCard(u) {
    selectedDetailUser = u;
    const card = document.getElementById("teamUserDetailCard");
    if (!card || !u) return;
    card.style.display = "block";
    const heading = document.getElementById("detailUserHeading");
    if (heading) heading.textContent = `${u.username} (${u.status || "active"})`;
    const meta = document.getElementById("detailUserMeta");
    if (meta) {
      const twoFa = u.totp_enabled ? "TOTP App" : "Email OTP";
      const lastLogin = u.last_login_at ? u.last_login_at.slice(0, 19).replace("T", " ") : "Never";
      const created = u.created_at ? u.created_at.slice(0, 19).replace("T", " ") : "-";
      const lockedText = u.locked_until ? ` · Locked until ${u.locked_until.slice(0, 19).replace("T", " ")}` : "";
      meta.textContent = `2FA: ${twoFa} · Must change pwd: ${u.must_change_password ? "Yes" : "No"} · Last login: ${lastLogin} · Created: ${created} by ${u.created_by || "system"}${lockedText}`;
    }
    const fullNameEl = document.getElementById("detailUserFullName");
    const emailEl = document.getElementById("detailUserEmail");
    const roleEl = document.getElementById("detailUserRole");
    const campusEl = document.getElementById("detailUserCampus");
    if (fullNameEl) fullNameEl.value = u.full_name || "";
    if (emailEl) emailEl.value = u.email || "";
    if (roleEl && u.role_key) roleEl.value = u.role_key;
    if (campusEl) campusEl.value = u.campus_scope || "";
    const unlockBtn = document.getElementById("btnUnlockUserDetail");
    if (unlockBtn) {
      unlockBtn.style.display = u.locked_until ? "inline-flex" : "none";
    }
    card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  async function resendEmailToUser(u, triggerBtn) {
    if (!u || !u.username) return;
    const origText = triggerBtn ? triggerBtn.textContent : "";
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.textContent = "Sending...";
    }
    try {
      const smtpCfg = S().collectSmtpForm ? S().collectSmtpForm(false) : {};
      const r = await fetch(`/api/users/${encodeURIComponent(u.username)}/resend-email`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ smtp: smtpCfg }),
      });
      const rd = await r.json();
      if (!r.ok) {
        S().showToast(rd.error || "Could not resend email");
        return;
      }
      if (rd.email_sent) {
        S().showToast(`Official account setup email sent to ${rd.to || u.email}`);
      } else {
        if (rd.set_url) {
          try {
            await navigator.clipboard.writeText(rd.set_url);
          } catch (_) {}
          window.alert(`Email not sent (${rd.email_note || "configure Email Setup"}) — 48h setup link copied:\n\n${rd.set_url}`);
        } else {
          S().showToast(rd.email_note || "Email not sent — configure SMTP in Email Setup");
        }
      }
    } finally {
      if (triggerBtn) {
        triggerBtn.disabled = false;
        triggerBtn.textContent = origText;
      }
    }
  }

  document.getElementById("btnCloseUserDetail")?.addEventListener("click", () => {
    const card = document.getElementById("teamUserDetailCard");
    if (card) card.style.display = "none";
    selectedDetailUser = null;
  });

  document.getElementById("btnSaveUserDetail")?.addEventListener("click", async () => {
    if (!selectedDetailUser) return;
    const btn = document.getElementById("btnSaveUserDetail");
    const origText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Saving...";
    try {
      const res = await fetch("/api/users", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: selectedDetailUser.username,
          full_name: document.getElementById("detailUserFullName")?.value || "",
          email: document.getElementById("detailUserEmail")?.value || "",
          role_key: document.getElementById("detailUserRole")?.value || selectedDetailUser.role_key,
          campus_scope: document.getElementById("detailUserCampus")?.value || "",
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        S().showToast(data.error || "Could not update user profile");
        return;
      }
      S().showToast(`Updated profile for ${selectedDetailUser.username}`);
      await loadTeamTab();
      const updated = Array.from(document.querySelectorAll("#teamUsersList .db-mini-item"));
      void updated;
      selectedDetailUser.full_name = document.getElementById("detailUserFullName")?.value || "";
      selectedDetailUser.email = document.getElementById("detailUserEmail")?.value || "";
      selectedDetailUser.role_key = document.getElementById("detailUserRole")?.value || selectedDetailUser.role_key;
      selectedDetailUser.campus_scope = document.getElementById("detailUserCampus")?.value || "";
      openUserDetailCard(selectedDetailUser);
    } finally {
      btn.disabled = false;
      btn.textContent = origText;
    }
  });

  document.getElementById("btnResendUserEmailDetail")?.addEventListener("click", async () => {
    if (!selectedDetailUser) return;
    const latestEmail = (document.getElementById("detailUserEmail")?.value || "").trim();
    const targetUser = { ...selectedDetailUser, email: latestEmail || selectedDetailUser.email };
    await resendEmailToUser(targetUser, document.getElementById("btnResendUserEmailDetail"));
  });

  document.getElementById("btnUnlockUserDetail")?.addEventListener("click", async () => {
    if (!selectedDetailUser) return;
    const btn = document.getElementById("btnUnlockUserDetail");
    btn.disabled = true;
    try {
      const res = await fetch("/api/users", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: selectedDetailUser.username, unlock: true }),
      });
      const data = await res.json();
      if (!res.ok) {
        S().showToast(data.error || "Could not unlock user");
        return;
      }
      S().showToast(`Unlocked ${selectedDetailUser.username}`);
      selectedDetailUser.locked_until = "";
      openUserDetailCard(selectedDetailUser);
      loadTeamTab();
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("btnCreateTeamUser")?.addEventListener("click", async () => {
    const btn = document.getElementById("btnCreateTeamUser");
    btn.disabled = true;
    btn.textContent = "Creating & Sending Email...";
    try {
      const smtpCfg = S().collectSmtpForm ? S().collectSmtpForm(false) : {};
      const res = await fetch("/api/users", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: document.getElementById("newUserUsername").value,
          email: document.getElementById("newUserEmail").value,
          full_name: document.getElementById("newUserFullName").value,
          role_key: document.getElementById("newUserRoleSelect").value,
          campus_scope: document.getElementById("newUserCampusScope").value,
          password: document.getElementById("newUserPassword").value,
          must_change_password: true,
          smtp: smtpCfg,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        S().showToast(data.error || "Could not create user");
        return;
      }
      ["newUserUsername", "newUserEmail", "newUserFullName", "newUserCampusScope", "newUserPassword"].forEach((id) => {
        document.getElementById(id).value = "";
      });
      loadTeamTab();
      S().showToast(
        data.email_sent
          ? `Created ${data.user.username} & emailed password!`
          : `Created ${data.user.username} (${data.email_note || "SMTP not configured"})`
      );
    } finally {
      btn.disabled = false;
      btn.textContent = "Create User Account";
    }
  });

  // Tab 5: Custom Roles (Super Admin)
  async function loadRolesTab() {
    await loadRolesMetadata();
    const grid = document.getElementById("customRolePermsGrid");
    grid.innerHTML = allPermDefs
      .map(
        (p) => `
        <label class="checkbox-row" style="font-size:11.5px;">
          <input type="checkbox" value="${esc(p.key)}" class="js-role-perm-cb" />
          <span>${esc(p.label)}</span>
        </label>`
      )
      .join("");

    const listEl = document.getElementById("rolesDirectoryList");
    listEl.innerHTML = "";
    allRoles.forEach((r) => {
      const card = document.createElement("div");
      card.className = "db-mini-item";
      card.innerHTML = `
        <div class="db-mini-item-top">
          <span>${esc(r.display_name)} <small>(${esc(r.role_key)})</small></span>
          <span>${(r.permissions || []).length} perms</span>
        </div>
        <div class="db-mini-item-sub">${esc(r.description || "")}</div>
        <div style="display:flex;gap:6px;margin-top:5px;">
          <button type="button" class="btn btn-secondary btn-sm js-role-edit">Edit Permissions</button>
          ${!r.is_system ? `<button type="button" class="btn btn-danger btn-sm js-role-del">Delete</button>` : ""}
        </div>
      `;
      card.querySelector(".js-role-edit").addEventListener("click", () => {
        document.getElementById("customRoleKey").value = r.role_key;
        document.getElementById("customRoleName").value = r.display_name;
        document.getElementById("customRoleDesc").value = r.description || "";
        const set = new Set(r.permissions || []);
        grid.querySelectorAll(".js-role-perm-cb").forEach((cb) => {
          cb.checked = set.has(cb.value);
        });
      });
      const delBtn = card.querySelector(".js-role-del");
      if (delBtn) {
        delBtn.addEventListener("click", async () => {
          await fetch(`/api/roles/${encodeURIComponent(r.role_key)}`, { method: "DELETE" });
          loadRolesTab();
        });
      }
      listEl.appendChild(card);
    });
  }

  document.getElementById("btnSaveCustomRole")?.addEventListener("click", async () => {
    const checkedPerms = Array.from(document.querySelectorAll(".js-role-perm-cb:checked")).map((c) => c.value);
    const res = await fetch("/api/roles", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        role_key: document.getElementById("customRoleKey").value.trim(),
        display_name: document.getElementById("customRoleName").value.trim(),
        description: document.getElementById("customRoleDesc").value.trim(),
        permissions: checkedPerms,
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      S().showToast(data.error || "Could not save role");
      return;
    }
    loadRolesTab();
    refreshUserSession();
    S().showToast(`Saved role: ${data.role.display_name}`);
  });

  // Tab 6: Analytics, Payroll & Audit Log
  async function loadAnalyticsTab() {
    const kpiGrid = document.getElementById("analyticsKpiGrid");
    const evList = document.getElementById("analyticsEventsList");
    const auditList = document.getElementById("securityAuditList");

    if (hasPerm("can_view_analytics")) {
      const res = await fetch("/api/analytics");
      if (res.ok) {
        const a = await res.json();
        kpiGrid.innerHTML = `
          <div class="db-kpi-card"><div class="db-kpi-label">Total Offers</div><div class="db-kpi-value">${a.total_offers}</div></div>
          <div class="db-kpi-card"><div class="db-kpi-label">Sent / Active</div><div class="db-kpi-value">${a.sent_total}</div></div>
          <div class="db-kpi-card"><div class="db-kpi-label">Portal Opens</div><div class="db-kpi-value">${a.opened_count}</div></div>
          <div class="db-kpi-card"><div class="db-kpi-label">Acceptance Rate</div><div class="db-kpi-value">${a.acceptance_rate}%</div></div>
        `;
        const campusHtml = (a.top_campuses || [])
          .map(([c, n]) => `<div class="db-mini-item"><div class="db-mini-item-top"><span>${esc(c)}</span><strong>${n}</strong></div></div>`)
          .join("");
        const evHtml = (a.recent_events || [])
          .map((e) => `<div class="db-mini-item"><div class="db-mini-item-top"><span>${esc(e.event_type)}</span><small>${esc(e.created_at)}</small></div><div class="db-mini-item-sub">${esc(e.actor_name)}</div></div>`)
          .join("");
        evList.innerHTML = campusHtml + evHtml || '<div class="empty-hint">No telemetry yet.</div>';
      }
    }

    if (hasPerm("can_view_audit")) {
      const res = await fetch("/api/audit-events");
      if (res.ok) {
        const d = await res.json();
        auditList.innerHTML = (d.events || [])
          .map(
            (ev) => `
            <div class="db-mini-item">
              <div class="db-mini-item-top"><span>${esc(ev.action)}</span><small>${esc(ev.actor_user)} (${esc(ev.actor_role)})</small></div>
              <div class="db-mini-item-sub">${esc(ev.target_type)} ${esc(ev.target_id)} · ${esc(ev.details || "")} · ${esc(ev.created_at)}</div>
            </div>`
          )
          .join("") || '<div class="empty-hint">No audit events recorded yet.</div>';
      }
    } else {
      auditList.innerHTML = '<div class="empty-hint">Audit log requires Auditor / Admin permission.</div>';
    }
  }

  document.getElementById("btnRefreshAnalytics")?.addEventListener("click", () => {
    if (S().withSectionSuspense) {
      S().withSectionSuspense(
        [
          { el: document.getElementById("analyticsKpiGrid"), variant: "kpis", count: 4 },
          { el: document.getElementById("analyticsEventsList"), variant: "cards", count: 3 },
          { el: document.getElementById("securityAuditList"), variant: "cards", count: 3 },
        ],
        loadAnalyticsTab,
        S().SUSPENSE_LOAD_MS || 2000
      );
    } else {
      loadAnalyticsTab();
    }
  });
  document.getElementById("btnExportPayrollCsv")?.addEventListener("click", () => {
    window.location.href = "/api/payroll-csv";
  });

  // Tab 7: Security, 2FA, Active Sessions & 30-Day Recycle Bin
  async function loadSecurityTab() {
    const twoFaBox = document.getElementById("twoFaAccountBox");
    const sessList = document.getElementById("activeSessionsList");
    const binList = document.getElementById("recycleBinList");

    const r2 = await fetch("/api/account/2fa");
    if (r2.ok) {
      const d = await r2.json();
      twoFaBox.innerHTML = `
        <div><strong>Two-Factor Authentication (2FA):</strong> ${d.enabled ? "Enabled" : "Disabled"}</div>
        <div class="db-mini-item-sub">Authenticator Key: <code>${esc(d.totp_secret)}</code></div>
        <button type="button" class="btn btn-secondary btn-sm" id="btnToggleSelf2Fa" style="margin-top:6px;">${d.enabled ? "Disable 2FA" : "Enable 2FA"}</button>
      `;
      twoFaBox.querySelector("#btnToggleSelf2Fa").addEventListener("click", async () => {
        const res = await fetch("/api/account/2fa", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: !d.enabled }),
        });
        const rd = await res.json();
        if (!res.ok) {
          S().showToast(rd.error || "Cannot change 2FA");
          return;
        }
        loadSecurityTab();
      });
    }

    const rs = await fetch("/api/sessions");
    if (rs.ok) {
      const sd = await rs.json();
      sessList.innerHTML = (sd.sessions || [])
        .map(
          (s) => `
          <div class="db-mini-item">
            <div class="db-mini-item-top"><span>${esc(s.username)} (${esc(s.ip_address)})</span><span>${s.session_id === sd.current_sid ? "Current" : "Active"}</span></div>
            <div class="db-mini-item-sub">${esc(s.last_seen_at)}</div>
          </div>`
        )
        .join("");
    }

    if (hasPerm("can_soft_delete")) {
      const rb = await fetch("/api/offers/recycle-bin");
      if (rb.ok) {
        const rbd = await rb.json();
        const items = rbd.offers || [];
        binList.innerHTML = items.length ? "" : '<div class="empty-hint">Recycle Bin is empty.</div>';
        items.forEach((o) => {
          const item = document.createElement("div");
          item.className = "db-mini-item";
          item.innerHTML = `
            <div class="db-mini-item-top"><span>${esc(o.candidate_name)}</span><small>Deleted ${esc(o.deleted_at || "")}</small></div>
            <div class="db-mini-item-sub">By ${esc(o.deleted_by || "")} · ${esc(o.role_title)}</div>
            <button type="button" class="btn btn-primary btn-sm js-rb-restore" style="margin-top:5px;">Restore</button>
          `;
          item.querySelector(".js-rb-restore").addEventListener("click", async () => {
            await fetch(`/api/offers/${encodeURIComponent(o.id)}/restore`, { method: "POST" });
            loadSecurityTab();
            S().loadOffers();
            S().showToast(`Restored ${o.candidate_name}`);
          });
          binList.appendChild(item);
        });
      }
    } else {
      binList.innerHTML = '<div class="empty-hint">Recycle Bin requires delete/restore permission.</div>';
    }
  }

  document.getElementById("btnRefreshRecycleBin")?.addEventListener("click", () => {
    if (S().withSectionSuspense) {
      S().withSectionSuspense(
        [
          { el: document.getElementById("twoFaAccountBox"), variant: "cards", count: 1 },
          { el: document.getElementById("activeSessionsList"), variant: "cards", count: 2 },
          { el: document.getElementById("recycleBinList"), variant: "cards", count: 3 },
        ],
        loadSecurityTab,
        S().SUSPENSE_LOAD_MS || 2000
      );
    } else {
      loadSecurityTab();
    }
  });
  document.getElementById("btnSignOutAllDevices")?.addEventListener("click", async () => {
    if (!window.confirm("Sign out all active sessions & clear 180-day device trust everywhere?")) return;
    await fetch("/api/sessions/sign-out-all", { method: "POST" });
    window.location.href = "/login";
  });

  document.getElementById("btnOpenDbVaultFromPortal")?.addEventListener("click", () => {
    S().closeModal("govHubModal");
    if (S().openDbVaultModal) S().openDbVaultModal();
  });

  document.getElementById("btnRotateVaultKey")?.addEventListener("click", async () => {
    const newKey = document.getElementById("rotateVaultKeyInput").value.trim();
    const res = await fetch("/api/db/rotate-key", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ new_key: newKey }),
    });
    const data = await res.json();
    if (!res.ok) {
      S().showToast(data.error || "Unlock Database Vault first to rotate Master Key");
      return;
    }
    document.getElementById("rotateVaultKeyInput").value = "";
    S().showToast("Database Vault Master Key rotated cleanly");
  });

  document.getElementById("btnSaveVaultIpAllowlist")?.addEventListener("click", async () => {
    const res = await fetch("/api/db/security-settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ vault_ip_allowlist: document.getElementById("vaultIpAllowlistInput").value.trim() }),
    });
    const data = await res.json();
    S().showToast(res.ok ? "Vault IP allowlist saved" : (data.error || "Unlock Database Vault first"));
  });

  if (window.OfferStudio) {
    window.OfferStudio.onStateChanged = refreshUserSession;
    window.OfferStudio.applyLockedClauseGuards = applyLockedClauseGuards;
  }

  refreshUserSession();
})();
