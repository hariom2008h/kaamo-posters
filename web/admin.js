(() => {
  const $ = (id) => document.getElementById(id);
  const H = { "X-Admin-Request": "1" };
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  async function api(path, opts = {}) {
    const r = await fetch(path, { credentials: "same-origin", ...opts, headers: { ...H, ...(opts.headers || {}) } });
    let j = null; try { j = await r.json(); } catch (e) {}
    if (r.status === 401 && path !== "/admin/api/login") { showLogin(); throw new Error("login"); }
    if (!r.ok) throw new Error((j && j.detail && (j.detail.messageHi || j.detail.error)) || "त्रुटि");
    return j;
  }
  const note = (t, ok) => { const m = $("msg"); m.textContent = t; m.className = "msg " + (ok ? "ok" : "err"); m.hidden = !t; };
  function showLogin() { $("login").hidden = false; $("panel").hidden = true; $("logout").hidden = true; }
  function showPanel() { $("login").hidden = true; $("panel").hidden = false; $("logout").hidden = false; loadAll(); }

  $("lgo").onclick = async () => {
    $("lerr").hidden = true;
    try { await api("/admin/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code: $("code").value }) }); $("code").value = ""; showPanel(); }
    catch (e) { $("lerr").textContent = e.message; $("lerr").hidden = false; }
  };
  $("code").addEventListener("keydown", (e) => { if (e.key === "Enter") $("lgo").click(); });
  $("logout").onclick = async () => { await api("/admin/api/logout", { method: "POST" }).catch(() => {}); showLogin(); };

  document.querySelectorAll("[data-tab]").forEach((b) => b.onclick = () => {
    document.querySelectorAll("[data-tab]").forEach((x) => x.classList.toggle("on", x === b));
    ["tpl", "keys", "set"].forEach((t) => $("tab-" + t).hidden = t !== b.dataset.tab);
  });

  async function loadTemplates() {
    const list = await api("/admin/api/templates");
    $("tlist").innerHTML = "<h2>टेम्पलेट</h2>" + (list.length ? "<table><tbody>" + list.map((t) => `<tr>
      <td><img class="thumb" src="/admin/api/templates/${encodeURIComponent(t.id)}/preview.jpg" alt=""></td>
      <td><b>${esc(t.name)}</b><br><small>${esc(t.id)} · v${t.version} ${t.builtin ? "· बिल्ट-इन" : ""}</small><br>${(t.categories || []).map((c) => `<span class="chip">${esc(c)}</span>`).join(" ")}</td>
      <td><label class="row" style="margin:0"><input type="checkbox" data-en="${esc(t.id)}" ${t.enabled ? "checked" : ""}> चालू</label>
          <label class="row" style="margin:6px 0 0"><input type="checkbox" data-pub="${esc(t.id)}" ${t.public ? "checked" : ""}> जनता को दिखे</label></td>
      <td>${t.builtin ? "" : `<button class="btn danger sm" data-del="${esc(t.id)}">हटाएँ</button>`}</td></tr>`).join("") + "</tbody></table>" : "<p class='hint'>कोई टेम्पलेट नहीं।</p>");
    $("tlist").querySelectorAll("[data-en]").forEach((c) => c.onchange = () => patch(c.dataset.en, { enabled: c.checked }));
    $("tlist").querySelectorAll("[data-pub]").forEach((c) => c.onchange = () => patch(c.dataset.pub, { public: c.checked }));
    $("tlist").querySelectorAll("[data-del]").forEach((b) => b.onclick = async () => {
      if (!confirm("यह टेम्पलेट हमेशा के लिए हटाएँ?")) return;
      try { await api("/admin/api/templates/" + encodeURIComponent(b.dataset.del), { method: "DELETE" }); note("हटा दिया।", true); loadTemplates(); } catch (e) { note(e.message); }
    });
  }
  async function patch(id, body) {
    try { await api("/admin/api/templates/" + encodeURIComponent(id), { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); note("सेव हो गया।", true); }
    catch (e) { note(e.message); loadTemplates(); }
  }
  $("tup").onclick = async () => {
    const files = $("tfiles").files; if (!files.length) return note("पहले फ़ाइलें चुनें।");
    const fd = new FormData(); for (const f of files) fd.append("files", f);
    $("tup").disabled = true;
    try { const j = await api("/admin/api/templates", { method: "POST", body: fd }); note("अपलोड हो गया: " + j.id + "। जाँचकर 'चालू' करें।", true); $("tfiles").value = ""; loadTemplates(); }
    catch (e) { note(e.message); } finally { $("tup").disabled = false; }
  };

  async function loadKeys() {
    const list = await api("/admin/api/keys");
    $("klist").innerHTML = "<h2>कुंजियाँ</h2>" + (list.length ? "<table><tbody>" + list.map((k) => `<tr>
      <td><b>${esc(k.name)}</b><br><small>${esc(k.prefix)}… · ${k.rate_per_hour}/घंटा · 24 घंटे में ${k.jobs_24h}</small><br><small>QR: ${esc(k.allowed_qr_hosts.join(", "))}</small>
        ${k.allowed_templates ? "<br><small>टेम्पलेट: " + esc(k.allowed_templates.join(", ")) + "</small>" : ""}</td>
      <td>${k.revoked ? '<span class="chip">रद्द</span>' : '<span class="chip ok">चालू</span>'}</td>
      <td>${k.revoked ? "" : `<button class="btn danger sm" data-rev="${esc(k.id)}">रद्द करें</button>`}</td></tr>`).join("") + "</tbody></table>" : "<p class='hint'>कोई कुंजी नहीं।</p>");
    $("klist").querySelectorAll("[data-rev]").forEach((b) => b.onclick = async () => {
      if (!confirm("यह कुंजी रद्द करें? इसे इस्तेमाल करने वाला ऐप तुरंत रुक जाएगा।")) return;
      try { await api("/admin/api/keys/" + encodeURIComponent(b.dataset.rev), { method: "DELETE" }); loadKeys(); } catch (e) { note(e.message); }
    });
  }
  $("kgo").onclick = async () => {
    const split = (s) => s.split(",").map((x) => x.trim()).filter(Boolean);
    try {
      const j = await api("/admin/api/keys", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: $("kname").value, allowed_qr_hosts: split($("khosts").value), rate_per_hour: +$("krate").value, allowed_templates: split($("ktpl").value) }) });
      $("kval").textContent = j.key; $("knew").hidden = false; note("", true); loadKeys();
    } catch (e) { note(e.message); }
  };

  async function loadSettings() {
    const s = await api("/admin/api/settings");
    $("s_en").checked = s.public_enabled === "1"; $("s_h").value = s.public_rate_per_hour; $("s_d").value = s.public_rate_per_day; $("s_c").value = s.public_daily_cap;
    const st = await api("/admin/api/stats");
    $("stats").textContent = JSON.stringify(st, null, 2);
  }
  $("sgo").onclick = async () => {
    try { await api("/admin/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ public_enabled: $("s_en").checked, public_rate_per_hour: $("s_h").value, public_rate_per_day: $("s_d").value, public_daily_cap: $("s_c").value }) });
      note("सेटिंग सेव हो गई।", true); } catch (e) { note(e.message); }
  };

  function loadAll() { loadTemplates().catch(() => {}); loadKeys().catch(() => {}); loadSettings().catch(() => {}); }
  api("/admin/api/me").then(showPanel).catch((e) => { if (e.message !== "login") showLogin(); });
})();
