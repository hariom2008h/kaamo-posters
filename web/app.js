(() => {
  const $ = (id) => document.getElementById(id);
  let tsToken = "", blobUrl = "", tsId = null;

  const show = (el, on) => { el.hidden = !on; };
  const fail = (m) => { $("err").textContent = m; show($("err"), !!m); };

  async function init() {
    try {
      const cfg = await (await fetch("/api/public/config")).json();
      if (!cfg.enabled) { show($("off"), true); $("go").disabled = true; }
      if (cfg.grievanceEmail) { $("grvlink").textContent = cfg.grievanceEmail; $("grvlink").href = "mailto:" + cfg.grievanceEmail; show($("grv"), true); }
      if (cfg.turnstileSiteKey) loadTurnstile(cfg.turnstileSiteKey);
    } catch (e) {}
    try {
      const list = await (await fetch("/api/public/templates")).json();
      show($("notpl"), list.length === 0);
      $("tpls").innerHTML = "";
      list.forEach((t, i) => {
        const l = document.createElement("label"); l.className = "tpl";
        const r = document.createElement("input"); r.type = "radio"; r.name = "tpl"; r.value = t.id; if (i === 0) r.checked = true;
        const im = document.createElement("img"); im.src = t.previewUrl; im.alt = ""; im.loading = "lazy";
        const sp = document.createElement("span"); sp.textContent = t.name;
        l.append(r, im, sp); $("tpls").append(l);
      });
    } catch (e) { fail("टेम्पलेट लोड नहीं हो सके। इंटरनेट जाँचकर पन्ना दोबारा खोलें।"); }
  }

  function loadTurnstile(siteKey) {
    const s = document.createElement("script");
    s.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit"; s.async = true;
    s.onload = () => { tsId = window.turnstile.render("#ts", { sitekey: siteKey, callback: (t) => { tsToken = t; } }); };
    document.head.append(s);
  }

  $("phone").addEventListener("input", () => show($("phonebox"), $("phone").value.trim().length > 0));

  $("form").addEventListener("submit", async (ev) => {
    ev.preventDefault(); fail("");
    const tpl = document.querySelector('input[name="tpl"]:checked');
    const file = $("photo").files[0];
    if (!tpl) return fail("पहले एक टेम्पलेट चुनें।");
    if (!$("name").value.trim()) return fail("अपना नाम लिखें।");
    if (!file) return fail("अपनी फ़ोटो चुनें।");
    if (!$("own").checked) return fail("नीचे की पुष्टि वाले डिब्बे पर टिक करें।");
    if ($("phone").value.trim() && !$("pconsent").checked) return fail("फ़ोन नंबर दिखाने की सहमति पर टिक करें, या नंबर हटा दें।");
    const fd = new FormData();
    fd.append("template_id", tpl.value); fd.append("name", $("name").value); fd.append("city", $("city").value);
    fd.append("title", $("title").value); fd.append("services", $("services").value); fd.append("phone", $("phone").value);
    fd.append("phone_consent", $("pconsent").checked ? "true" : "false"); fd.append("owner_confirm", "true");
    fd.append("turnstile_token", tsToken); fd.append("photo", file);
    $("go").disabled = true; show($("wait"), true); show($("done"), false);
    try {
      const r = await fetch("/api/public/posters", { method: "POST", body: fd });
      const j = await r.json();
      if (!r.ok) throw new Error((j.detail && j.detail.messageHi) || "कुछ गड़बड़ हुई। फिर कोशिश करें।");
      await poll(j.jobId);
    } catch (e) {
      show($("wait"), false); fail(e.message || "कुछ गड़बड़ हुई।");
      if (window.turnstile && tsId !== null) { window.turnstile.reset(tsId); tsToken = ""; }
    } finally { $("go").disabled = false; }
  });

  async function poll(id) {
    for (let i = 0; i < 80; i++) {
      await new Promise((r) => setTimeout(r, i < 3 ? 900 : 1500));
      let j;
      try { j = await (await fetch("/api/public/posters/" + id)).json(); } catch (e) { continue; }
      if (j.status === "done") return finish(j.files.status);
      if (j.status === "failed") throw new Error(j.errorMessageHi || "पोस्टर नहीं बन सका।");
    }
    throw new Error("पोस्टर में ज़्यादा समय लग रहा है। थोड़ी देर बाद फिर कोशिश करें।");
  }

  async function finish(url) {
    const blob = await (await fetch(url)).blob();
    if (blobUrl) URL.revokeObjectURL(blobUrl);
    blobUrl = URL.createObjectURL(blob);
    $("img").src = blobUrl; $("dl").href = blobUrl;
    show($("wait"), false); show($("done"), true); $("done").scrollIntoView({ behavior: "smooth" });
    $("share").onclick = async () => {
      const f = new File([blob], "poster.png", { type: blob.type });
      if (navigator.canShare && navigator.canShare({ files: [f] })) { try { await navigator.share({ files: [f] }); } catch (e) {} }
      else { $("dl").click(); }
    };
  }

  $("again").addEventListener("click", () => { show($("done"), false); window.scrollTo({ top: 0, behavior: "smooth" }); });
  init();
})();
