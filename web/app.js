"use strict";
const VERZIJA = "2.1.0";
const app = document.getElementById("app");
const ZNAK = '<svg viewBox="0 0 32 32" aria-hidden="true"><path d="M3 17h7l3-9 5 16 3-7h8" fill="none" stroke="#ffb84d" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
const KARTICE = { pregled: "Pregled", poruke: "Poruke", brojke: "Brojke", uskoro: "Uskoro", novosti: "Novosti", obavijesti: "Obavijesti", zahtjevi: "Zahtjevi", postavke: "Postavke", informacije: "Informacije" };
let P, izvorno, ponuda, stanje = null, kartica = "pregled", satovi = [];

// Sav tekst ide kroz textContent, pa podaci sa servera ne mogu ubaciti HTML
function h(oznaka, svojstva, ...djeca) {
  const [ime, ...klase] = oznaka.split(".");
  const e = document.createElement(ime);
  if (klase.length) e.className = klase.join(" ");
  for (const [k, v] of Object.entries(svojstva || {})) {
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k in e && k !== "list") e[k] = v;
    else e.setAttribute(k, v);
  }
  e.append(...djeca.flat().filter(d => d !== null && d !== undefined && d !== false));
  return e;
}
// Ikonice izbornika
const IKONE = {
  pregled: '<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/>',
  poruke: '<path d="M21 12a8 8 0 0 1-8 8H4l2-3.2A8 8 0 1 1 21 12Z"/><path d="M9 10.5h8M9 14h5"/>',
  brojke: '<path d="M5 20v-7M12 20V4M19 20v-11"/>',
  uskoro: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  novosti: '<path d="M4 5h13v13a2 2 0 0 0 2 2H6a2 2 0 0 1-2-2Z"/><path d="M17 9h3v9a2 2 0 0 1-2 2M8 9h5M8 13h5M8 16h3"/>',
  obavijesti: '<path d="M6 16V11a6 6 0 1 1 12 0v5l2 2H4Z"/><path d="M10 21h4"/>',
  zahtjevi: '<path d="M3 13l3-8h12l3 8v6H3Z"/><path d="M3 13h5l1.5 3h5L16 13h5"/>',
  postavke: '<path d="M4 7h9M19 7h1M4 17h1M11 17h9"/><circle cx="16" cy="7" r="3"/><circle cx="8" cy="17" r="3"/>',
  informacije: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.2v.1"/>',
  odjava: '<path d="M10 4H5v16h5M15 8l4 4-4 4M19 12H9"/>' };
function ikona(oznaka, k, ime, svojstva) {
  const e = h(oznaka, { "aria-label": ime, "data-ime": ime, ...svojstva });
  e.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${IKONE[k]}</svg>`;
  return e;
}
const marka = () => { const e = h("div.marka"); e.innerHTML = ZNAK; e.append(h("span", {}, "Homelab Pulse"), h("small", {}, "v" + VERZIJA)); return e; };

function javi(tekst, lose) {
  const e = h("div.staklo" + (lose ? ".lose" : ""), {}, tekst);
  document.getElementById("poruke").append(e);
  setTimeout(() => e.remove(), lose ? 8000 : 4000);
}

async function api(put, tijelo) {
  const o = await fetch("/api/" + put, tijelo === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json", "X-Pulse": "1" }, body: JSON.stringify(tijelo) });
  const d = await o.json().catch(() => ({}));
  if (o.status === 401 && put !== "prijava") { prijava(); throw new Error("Prijava je istekla"); }
  if (!o.ok) throw new Error(d.greska || "Nešto nije uspjelo");
  return d;
}
async function uz(gumb, posao) {
  gumb.disabled = true;
  try { return await posao(); } catch (e) { javi(e.message, true); } finally { gumb.disabled = false; }
}

// ---------- prijava
const poljeKoda = id => h("input", { type: "text", inputMode: "numeric", autocomplete: "one-time-code", placeholder: "6 brojki", maxLength: 7, required: true, id });
async function prijava() {
  satovi.forEach(clearInterval); satovi = [];
  const { lozinka, korisnik, kod: trazi, zapamcen } = await fetch("/api/ja").then(o => o.json());
  const kod = trazi && !zapamcen;
  const ime = korisnik && h("input", { type: "text", autocomplete: "username", autocapitalize: "none", required: true, id: "korisnik" });
  const broj_ = kod && poljeKoda("kod");
  const zapamti = kod && h("input.prekidac", { type: "checkbox", role: "switch" });
  const polje = h("input", { type: "password", autocomplete: "current-password", required: true, id: "lozinka" });
  const greska = h("p.greska.malo", { role: "alert" });
  const gumb = h("button.gumb.glavni", {}, "Uđi");
  app.replaceChildren(h("div.prijava", {}, h("form.staklo", {
    onsubmit: async e => {
      e.preventDefault(); gumb.disabled = true; greska.textContent = "";
      try { await api("prijava", { lozinka: polje.value, korisnik: ime?.value, kod: broj_?.value, zapamti: zapamti?.checked }); await pokreni(); }
      catch (x) { greska.textContent = x.message; if (broj_) broj_.value = ""; polje.select();
        if (zapamcen && !(await fetch("/api/ja").then(o => o.json())).zapamcen) return prijava(); }  // 7 dana je isteklo dok je stranica bila otvorena
      gumb.disabled = false;
    } }, marka(), lozinka
      ? [ime && [h("label", { htmlFor: "korisnik" }, "Korisničko ime"), ime], h("label", { htmlFor: "lozinka" }, "Lozinka"), polje,
        broj_ && [h("label", { htmlFor: "kod" }, "Kod iz aplikacije Authenticator"), broj_,
          h("label.zapamti", {}, zapamti, h("span", {}, "Zapamti ovaj uređaj 7 dana", h("div.tiho.malo", {}, "Samo na svom uređaju")))], greska, gumb].flat()
      : h("p.tiho", {}, "Lozinka još nije postavljena. Postavlja se u konzoli kontejnera naredbom pulse-lozinka."))));
  (ime || polje).focus();
}

// ---------- okvir
const izmijenjeno = () => JSON.stringify(P) !== izvorno;
function promjena() { const t = document.querySelector(".traka"); if (t) t.hidden = !izmijenjeno(); }

function crtaj() {
  const gumbi = Object.entries(KARTICE).map(([k, ime]) =>
    ikona("button", k, ime, { onclick: () => { kartica = k; crtaj(); scrollTo(0, 0); }, ...(k === kartica ? { "aria-current": "page" } : {}) }));
  const spremi = h("button.gumb.glavni", { onclick: () => uz(spremi, async () => {
    await api("postavke", P); izvorno = JSON.stringify(P); promjena();
    javi("Spremljeno. Bot se ponovno pokreće."); await cekajBota(); }) }, "Spremi");
  app.replaceChildren(h("div.okvir", {},
    h("aside.staklo", {}, marka(), h("nav", { "aria-label": "Kartice" }, gumbi),
      h("div.odjava", {}, ikona("button.gumb.mali", "odjava", "Odjava", { onclick: async () => { await api("odjava", {}); prijava(); } }))),
    h("main", {}, h("div.vrh", {}, h("h1", {}, KARTICE[kartica]), h("div", { id: "znacka" })), h("div", { id: "sadrzaj", style: "display:grid;gap:18px" }))),
    h("div.traka.staklo", { hidden: !izmijenjeno() }, "Nespremljene promjene",
      h("button.gumb", { onclick: () => { P = JSON.parse(izvorno); crtaj(); } }, "Odbaci"), spremi));
  osvjeziStanje();
  document.getElementById("sadrzaj").replaceChildren(...[STRANICE[kartica]()].flat());
}
const osvjeziSadrzaj = () => { document.getElementById("sadrzaj").replaceChildren(...[STRANICE[kartica]()].flat()); promjena(); };

async function ucitajStanje() {
  try { stanje = await api("stanje"); } catch { return; }
  osvjeziStanje();
  if (kartica === "pregled" && document.getElementById("sadrzaj")) osvjeziSadrzaj();
}
const bitiUredu = () => stanje?.bot && (stanje.krug ? stanje.sada - stanje.krug < P.interval_s * 3 + 60 : stanje.sada - stanje.pokrenut < 90);
function slobodno(zauzeto, ukupno) {
  const [s, u] = [gb(ukupno - zauzeto), gb(ukupno)], mjera_ = u.slice(-3);
  return `slobodno ${s.endsWith(mjera_) ? s.slice(0, -3) : s} od ${u}`;  // ista mjera samo jednom, da stane u karticu
}
const RAZDOBLJA = { 1: "24 sata", 3: "3 dana", 7: "7 dana", 30: "mjesec dana", sve: "ukupno" };
function znackaDodano() {
  let odabir = "7";
  try { odabir = localStorage.getItem("dodano") in RAZDOBLJA ? localStorage.getItem("dodano") : odabir; } catch {}
  const broj = h("span");
  const izbor = h("select", { "aria-label": "Razdoblje", onchange: () => { try { localStorage.setItem("dodano", izbor.value); } catch {} e.osvjezi(); } },
    ["1", "3", "7", "30", "sve"].map(k => h("option", { value: k }, RAZDOBLJA[k])));
  izbor.value = odabir;
  const e = h("span.znacka.staklo.dodano", { title: "Radarr i Sonarr. Bez onoga što je u međuvremenu obrisano." }, "Dodano", izbor, broj);
  e.osvjezi = () => { const d = stanje.dodano; broj.textContent = [d.movie && `filmova ${d.movie[izbor.value]}`, d.tv && `serija ${d.tv[izbor.value]}`].filter(Boolean).join(", "); };
  return e;
}
function osvjeziStanje() {
  const z = document.getElementById("znacka");
  if (!z || !stanje) return;
  const dobro = bitiUredu();
  const n = stanje.zatrazeno;
  let d = z.querySelector(".dodano");
  if (stanje.dodano && !d) z.prepend(d = znackaDodano());
  if (!stanje.dodano) d?.remove();
  else d.osvjezi();
  while (z.lastChild && z.lastChild !== d) z.lastChild.remove();  // izbornik ostaje, inače bi se zatvorio dok biraš
  z.append(...(n ? [["Zatraženo filmova", n.movie], ["Zatraženo serija", n.tv]].map(([ime, koliko]) =>
    h("span.znacka.staklo", { title: "Preko Discorda" }, `${ime}: ${koliko}`)) : []),
    h("span.znacka.staklo", {}, h("span.tocka" + (dobro ? "" : ".lose")),
    !stanje.bot ? "Bot ne odgovara" : !dobro ? "Bot kasni" : stanje.krug ? `Bot radi, osvježeno u ${sat(stanje.krug)}` : "Bot se pokreće"));
}
async function cekajBota() {
  const od = Date.now(), prije = stanje?.pokrenut;
  while (Date.now() - od < 40000) {
    await new Promise(r => setTimeout(r, 2000));
    await ucitajStanje();
    if (stanje?.bot && stanje.pokrenut !== prije && stanje.krug) { javi("Bot radi s novim postavkama."); return; }
  }
  javi("Bot se još nije javio. Ako ne proradi, na Pregledu odaberi Vrati prethodno.", true);
}

// ---------- sitnice
const sat = t => new Date(t * 1000).toLocaleTimeString("hr", { hour: "2-digit", minute: "2-digit" });
const jedna = x => x.toLocaleString("hr", { maximumFractionDigits: 1 });
const gb = b => b >= 2 ** 40 ? jedna(b / 2 ** 40) + " TB" : jedna(b / 2 ** 30) + " GB";
const kutija = (naslov, desno, ...d) => h("section.kutija.staklo", {}, h("header", {}, h("h2", {}, naslov), desno), ...d);
const red = (opis, napomena, ...polje) => h("label.red", {}, h("span.opis", {}, opis, napomena && h("div.tiho.malo", {}, napomena)), h("span.polje", {}, ...polje));
const siroko = e => (e.classList.add("siroko"), e);
const prekidac = (o, k, ime) => h("input.prekidac", { type: "checkbox", role: "switch", checked: o[k], ...(ime ? { "aria-label": ime } : {}), onchange: e => { o[k] = e.target.checked; promjena(); } });
const broj = (o, k, od, do_, ime) => h("input", { type: "number", min: od, max: do_, value: o[k], ...(ime ? { "aria-label": ime } : {}), oninput: e => { o[k] = e.target.value === "" ? null : Number(e.target.value); promjena(); } });
const tekst = (o, k, ime) => h("input", { type: "text", value: o[k] ?? "", ...(ime ? { "aria-label": ime } : {}), oninput: e => { o[k] = e.target.value; promjena(); } });
const mjera = (ime, vrijednost, posto) => h("div.mjera", {}, h("div", {}, h("span.tiho", {}, ime), h("b", {}, vrijednost)),
  posto != null && h("div.crta", {}, h("i" + (posto > 90 ? ".puno" : ""), { style: `width:${Math.min(100, posto)}%` })));

// ---------- kartice
const STRANICE = {
  pregled() {
    if (!stanje) return h("p.tiho", {}, "Učitavam…");
    const pokreni_ = h("button.gumb", { onclick: () => uz(pokreni_, async () => { await api("pokreni", {}); javi("Bot se ponovno pokreće."); await cekajBota(); }) }, "Ponovno pokreni bota");
    const vrati = h("button.gumb", { disabled: !stanje.povijest, onclick: () => {
      if (confirm("Vratiti postavke od prije zadnjeg spremanja?")) uz(vrati, async () => { await api("vrati", {}); await ucitajPostavke(); crtaj(); javi("Vraćene su prethodne postavke."); await cekajBota(); });
    } }, "Vrati prethodno");
    const uredaji = (stanje.pregled || []).map(s => s.usluge
      ? kutija(s.ime, null, h("div.usluge", {}, Object.entries(s.usluge).map(([i, r]) => h("span.znacka", {}, h("span.tocka" + (r ? "" : ".lose")), i + (r ? "" : " ne radi")))))
      : kutija(s.ime, h("span.znacka", {}, h("span.tocka" + (s.radi ? "" : ".lose")), s.radi ? `Gleda: ${s.gleda ?? "?"}` : "Jellyfin ne odgovara"),
        s.cpu == null ? h("p.tiho", {}, "Nema podataka o stroju") : [
          h("p.tiho.malo", {}, s.model || ""),
          mjera("Procesor", `${s.cpu.toFixed(0)} %` + (s.temp != null ? ` · ${s.temp.toFixed(0)} °C` : ""), s.cpu),
          mjera("Memorija", `${gb(s.ram[0])} od ${gb(s.ram[1])}`, 100 * s.ram[0] / s.ram[1]),
          ...s.gpu.map(g => mjera(g[0].replace("NVIDIA GeForce ", ""), `${g[1] ?? "?"} %` + (g[3] != null ? ` · ${g[3]} °C` : ""), g[1])),
          ...s.diskovi.map(d => mjera(d[0][0].toUpperCase() + d[0].slice(1), slobodno(d[1], d[2]), 100 * d[1] / d[2])),
          mjera("Radi", s.uptime || "?")]));
    return [
      h("div.mreza", {}, uredaji.length ? uredaji : h("p.tiho", {}, stanje.bot ? "Prvo očitanje stiže za nekoliko sekundi." : "Bot ne odgovara, pa nema očitanja.")),
      kutija("Upozorenja", null, stanje.greske?.length
        ? h("ul.greske", {}, stanje.greske.slice(0, 8).map(g => h("li", {}, h("span.tiho", {}, sat(g.vrijeme)), h("span", {}, g.tekst), h("span.tiho", {}, g.puta > 1 ? `${g.puta}×` : ""))))
        : h("p.tiho", {}, "Nema upozorenja od zadnjeg pokretanja.")),
      kutija("Bot", null, h("div.dodaj", {}, pokreni_, vrati))];
  },

  poruke() {
    const IMENA = { procesor: "Procesor i temperatura", grafika: "Grafička", memorija: "Memorija", pohrana: "Pohrana", mreza: "Mreža", uptime: "Uptime" };
    const polja = P.poruke.polja;
    return [
      kutija("Osvježavanje i dojave", null,
        red("Osvježi poruke svakih", "Od 30 do 3600 sekundi", broj(P, "interval_s", 30, 3600), "sekundi"),
        red("Javi ispad nakon", "Toliko provjera zaredom bez odgovora", broj(P, "promasaja_do_dojave", 1, 60), "promašaja"),
        siroko(red("ID kanala sa statusom", "Desni klik na kanal, Copy Channel ID", tekst(P, "kanal_id")))),
      kutija("Podaci o stroju", prekidac(P.poruke, "detalji", "Podaci o stroju"),
        h("p.tiho.malo", {}, "Odaberi što piše na karticama servera. Kad je isključeno, ostaje samo kratki pregled."),
        Object.entries(IMENA).map(([k, ime]) => red(ime, "", h("input.prekidac", { type: "checkbox", role: "switch", checked: polja.includes(k), onchange: e => {
          P.poruke.polja = Object.keys(IMENA).filter(x => x === k ? e.target.checked : P.poruke.polja.includes(x)); promjena(); } }))))];
  },

  brojke() {
    const IMENA = { status: "Status", clanova: "Članovi", online: "Online", racuna: "Jellyfin računi", gleda: "Sada gleda" };
    return [
      kutija("Kanali s brojkama", null,
        h("p.tiho.malo", {}, "Tekst možeš mijenjati po volji, zajedno s emojijem. Na mjesto {broj} dolazi brojka. Discord dopušta promjenu imena svakih 5 do 6 minuta."),
        Object.entries(IMENA).flatMap(([k, ime]) => [
          siroko(red(ime, stanje?.brojke?.[k] ? `Sada: ${stanje.brojke[k]}` : "", tekst(P.brojke[k], "tekst", ime), prekidac(P.brojke[k], "ukljuceno", `${ime} uključeno`))),
          k === "status" && siroko(red("Status pri ispadu", "{broj} je popis onoga što ne radi", tekst(P.brojke.status, "tekst_pad")))]),
        h("p.tiho.malo", {}, "Isključeni kanal zadržava zadnje ime. Ako ga ne želiš vidjeti, obriši ga u Discordu.")),
      kutija("Kategorija", null, siroko(red("ID kategorije", "U njoj mora biti prazan glasovni kanal za svaku uključenu brojku", tekst(P, "kategorija_id"))))];
  },

  uskoro() {
    const n = P.novosti, k = n.kalendar;
    const proba = h("button.gumb", { onclick: () => {
      if (izmijenjeno()) return javi("Prvo spremi promjene.", true);
      if (confirm("Poslati probnu objavu u Discord kanal? Vidjet će je svi članovi.")) uz(proba, async () => {
        const { naslova } = await api("proba", {}); javi(naslova ? `Poslano, naslova: ${naslova}.` : "U kalendaru nema ničega za te dane, pa ništa nije poslano."); });
    } }, "Pošalji probnu objavu");
    const nova = h("input", { type: "text", placeholder: "Ime serije ili filma", "aria-label": "Izostavi naslov" });
    const dodajNaslov = e => { e.preventDefault(); const v = nova.value.trim(); if (!v) return;
      if (!k.izostavi.some(x => x.toLowerCase() === v.toLowerCase())) k.izostavi.push(v); osvjeziSadrzaj(); };

    return [
      kutija("Najave iz kalendara", prekidac(k, "ukljuceno", "Najave iz kalendara"),
        red("Dana unaprijed", "", broj(k, "dana", 1, 30)),
        red("Objavi nakon", "Jednom dnevno, samo ono što još nije najavljeno", broj(k, "sat", 0, 23), "sati"),
        siroko(red("ID kanala za najave", "", tekst(n, "kanal"))),
        h("div", {}, proba)),
      kutija("Izostavi iz najava", null,
        h("p.tiho.malo", {}, "Dovoljan je dio imena, npr. House Hunters."),
        k.izostavi.length > 0 && h("div.oznake", {}, k.izostavi.map((x, i) => h("span.oznaka", {}, x, h("button", { "aria-label": `Vrati ${x}`, onclick: () => { k.izostavi.splice(i, 1); osvjeziSadrzaj(); } }, "✕")))),
        h("form.dodaj", { onsubmit: dodajNaslov }, nova, h("button.gumb", {}, "Izostavi")))];
  },

  novosti() {
    const n = P.novosti;
    const imeI = h("input", { type: "text", placeholder: "Ime", "aria-label": "Ime izvora", hidden: true });
    const adrI = h("input", { type: "url", placeholder: "https://…/feed", "aria-label": "RSS adresa", hidden: true });
    const ima = new Set(n.rss.map(r => r.adresa));
    const izbor = h("select", { "aria-label": "Izvor", onchange: () => { imeI.hidden = adrI.hidden = izbor.value !== "vlastito"; } },
      h("option", { value: "" }, "Odaberi izvor…"),
      Object.entries(ponuda).map(([g, i]) => h("optgroup", { label: g }, Object.entries(i).filter(([, a]) => !ima.has(a)).map(([ime, a]) => h("option", { value: a }, ime)))),
      h("option", { value: "vlastito" }, "Vlastita RSS adresa…"));
    const dodajI = h("button.gumb", { onclick: () => uz(dodajI, async () => {
      if (!izbor.value) throw new Error("Prvo odaberi izvor.");
      const svoje = izbor.value === "vlastito", adresa = svoje ? adrI.value.trim() : izbor.value;
      const ime = svoje ? imeI.value.trim() : izbor.selectedOptions[0].textContent;
      if (!ime) throw new Error("Upiši ime izvora.");
      if (ima.has(adresa)) throw new Error("Taj izvor već imaš.");
      const { naslovi } = await api("provjeri", { vrsta: "rss", adresa });
      n.rss.push({ ime, adresa, ukljuceno: true, najvise: 3, svakih_sati: 24 }); osvjeziSadrzaj();
      javi(`${ime} radi. Zadnji članak: ${naslovi[0]}`); }) }, "Dodaj");
    return kutija("Članci s interneta", null,
        siroko(red("ID kanala za članke", "Desni klik na kanal, Copy Channel ID. Prazno znači isti kanal kao najave.", tekst(n, "kanal_clanaka"))),
        n.rss.map((r, i) => h("div.red", {}, h("span.opis", {}, r.ime, h("div.tiho.malo", {}, r.adresa)),
          h("span.polje", {}, "najviše", broj(r, "najvise", 1, 10, `${r.ime}: najviše članaka`), "svakih", broj(r, "svakih_sati", 1, 168, `${r.ime}: razmak u satima`), "h", prekidac(r, "ukljuceno", `${r.ime} uključen`),
            h("button.gumb.mali", { onclick: () => { n.rss.splice(i, 1); osvjeziSadrzaj(); } }, "Ukloni")))),
        h("div.dodaj", {}, izbor, imeI, adrI, dodajI));
  },

  obavijesti() {
    const o = P.obavijesti;
    const javi_ = { dodano: "Naslov dodan", obrisano: "Naslov obrisan", rucno: "Treba tvoja ruka", problem: "Problem u programu", verzija: "Nova verzija programa",
      preuzima: "Početak preuzimanja", stiglo: "Stiglo", preimenovano: "Preimenovano", datoteka: "Datoteka obrisana ili zamijenjena" };
    const program = (k, ime) => vrsta(k, ime, `${ime} javlja Pulseu, a ovdje biraš što ide na Discord.`,
      ...Object.entries(javi_).map(([v, opis]) => red(opis, v === "stiglo" ? "Novi naslovi već se javljaju kad stignu na Jellyfin" : "", prekidac(o[k].javi, v, `${ime}: ${opis}`))));
    const vrsta = (k, naslov, opis, ...jos) => kutija(naslov, prekidac(o[k], "ukljuceno", naslov),
      h("p.tiho.malo", {}, opis), siroko(red("ID kanala", "", tekst(o[k], "kanal", `${naslov}: ID kanala`))), ...jos);
    return [
      vrsta("filmovi", "Novi filmovi", "Kad film stigne na Jellyfin. „Just for you“ se ne javlja, ni bolja kopija istog filma."),
      vrsta("serije", "Nove serije", "Epizode iste sezone koje stignu zajedno idu u jednu poruku."),
      vrsta("alarmi", "Alarmi s routera", "Stižu odmah, najkasnije za pola minute."),
      kutija("Iskopčan kabel", prekidac(o.portovi, "ukljuceno", "Iskopčan kabel"),
        h("p.tiho.malo", {}, "Pulse svakih pola minute čita stanje portova na routeru i switchu. Poruke idu u kanal za alarme. Treba ključ za router, na kartici Postavke."),
        siroko(red("Ne javljaj za", "Ime uređaja i broj porta, odvojeno zarezom", tekst(o.portovi, "izostavi", "Portovi koji se ne javljaju"))),
        siroko(red("Nazivi portova", "Npr. SWITCH 1 = NAS, SWITCH 2 = računalo", tekst(o.portovi, "nazivi", "Nazivi portova")))),
      vrsta("prijetnje", "Prijetnje na routeru", "Skupljaju se u jednu poruku. Ako prijetnja nije blokirana, to se istakne.",
        red("Pošalji svakih", "Ako nema novih, nema ni poruke", broj(o.prijetnje, "svakih_min", 5, 1440), "minuta"),
        siroko(red("Nazivi adresa", "Za adrese koje nemaju ime u DNS-u, npr. 192.0.2.10 = nginx", tekst(o.prijetnje, "nazivi", "Nazivi adresa")))),
      vrsta("zastoj", "Zapela preuzimanja", "Kad preuzimanje u Sonarru ili Radarru stoji ili ima grešku. Javlja se jednom po preuzimanju.",
        red("Javi nakon", "", broj(o.zastoj, "sati", 1, 72), "sati")),
      vrsta("skidanje", "Skidalica", "Kad se nešto preuzme, stigne naziv, veličina, broj datoteka, tracker i mapa.",
        red("Živi prikaz", "Jedna poruka na dnu kanala: što se sada skida, koliko je gotovo i kojom brzinom", prekidac(o.skidanje, "uzivo", "Živi prikaz")),
        ...o.skidanje.seedbox.map(b => red(b.ime, b.adresa, prekidac(b, "ukljuceno", b.ime))),
        red("NZBGet", o.skidanje.nzbget.adresa, prekidac(o.skidanje.nzbget, "ukljuceno", "NZBGet")),
        red("Javi i početak skidanja", "Posebna poruka, uz živi prikaz obično nije potrebna", prekidac(o.skidanje, "pocetak", "Javi i početak skidanja")),
        red("I ono što pokrenu Sonarr i Radarr", "Javi i njihova gotova preuzimanja; u živom su prikazu uvijek", prekidac(o.skidanje, "i_arr", "I ono što pokrenu Sonarr i Radarr"))),
      program("sonarr", "Sonarr"), program("radarr", "Radarr")];
  },

  zahtjevi() {
    const z = P.zahtjevi;
    return [
      kutija("Traženje filmova i serija", prekidac(z, "ukljuceno", "Traženje filmova i serija"),
        h("p.tiho.malo", {}, "Na Discordu se upiše /film ili /serija i naziv, a Pulse zahtjev preda Seerru u ime te osobe. Treba Seerr ključ, na kartici Postavke."),
        stanje?.kljucevi?.SEERR_API_KEY === false && h("p.greska.malo", {}, "Seerr ključ još nije upisan."),
        siroko(red("ID kanala za zahtjeve", "Naredbe rade samo u ovom kanalu, a tu stižu i dojave", tekst(z, "kanal"))),
        siroko(red("Tko odobrava", "Discord ID osobe. Prazno znači vlasnik Discord servera", tekst(z, "odobrava"))),
        red("Najviše zahtjeva tjedno", "Po osobi, 0 znači bez ograničenja. Za osobu koja odobrava ne vrijedi", broj(z, "tjedno", 0, 100))),
      kutija("Tko smije tražiti", null,
        h("p.tiho.malo", {}, "Samo osobe koje dodaš. Kad netko nov prvi put zatraži naslov, dobiješ privatnu poruku s gumbom Dodaj korisnika. Pulse mu tada napravi Seerr račun kojim se ne može prijaviti na Seerr stranicu. Vezu možeš promijeniti ili ukloniti naredbom /povezi."),
        h("p.tiho.malo", {}, "Zatim dobiješ Odobri i Odbij za svaki naslov. Te poruke vidi i o njima odlučuje samo osoba upisana gore, zato joj na Discordu moraju biti dopuštene privatne poruke članova servera."))];
  },

  informacije() {
    const naredba = (ime, opis, napomena) => h("div.naredba", {}, h("code", {}, ime), h("div", {}, opis, napomena && h("div.tiho.malo", {}, napomena)));
    return [
      !P.zahtjevi.ukljuceno && kutija("Naredbe su isključene", null, h("p.tiho", {}, "Uključuju se na kartici Zahtjevi.")),
      kutija("Naredbe za sve članove", null, h("div", {},
        naredba("/film naziv", "Zatraži film", "Radi samo u kanalu za zahtjeve. Primjer: /film Dune"),
        naredba("/serija naziv", "Zatraži seriju i odaberi sezone", "Radi samo u kanalu za zahtjeve. Primjer: /serija Severance"),
        naredba("/nedavno", "Zadnje dodani filmovi i serije"),
        naredba("/preporuka", "Predloži nešto za gledanje", "Po želji odaberi vrstu: film ili serija"),
        naredba("/statistika", "Što se najviše gledalo", "Zadnjih 7 ili 30 dana. Tko je koliko gledao vidi samo administrator. Treba Jellyfinov dodatak Playback Reporting"),
        naredba("/vrijeme grad", "Vrijeme sada i prognoza za četiri dana", "Ako ima više gradova istog imena, dodaj državu. Primjer: /vrijeme Rijeka, Hrvatska"))),
      kutija("Naredbe samo za administratora", null, h("div", {},
        naredba("/status", "Rade li serveri i usluge", "Provjerava se u trenutku kad je pokreneš"),
        naredba("/sadagleda", "Tko trenutačno gleda i što"),
        naredba("/skida", "Što se upravo skida i koliko je ostalo", "Praćenje preuzimanja uključuje se na kartici Obavijesti"),
        naredba("/disk", "Koliko je mjesta ostalo na diskovima"),
        naredba("/povezi član", "Poveži člana s njegovim Seerr računom", "Uz dodatak ukloni veza se briše, pa član više ne može tražiti"))),
      kutija("Kako rade", null, h("p.tiho", {}, "U Discordu upiši kosu crtu i ime naredbe. Odgovor vidi samo osoba koja ju je pokrenula."))].filter(Boolean);
  },

  postavke() {
    const s = P.obavijesti.skidanje, kal = P.novosti.kalendar;
    const ukloni = (ime, posao) => h("button.gumb.mali", { "aria-label": `Ukloni ${ime}`, onclick: () => { posao(); osvjeziSadrzaj(); } }, "Ukloni");
    const provjeri = (ime, adresa) => { const g = h("button.gumb.mali", { "aria-label": `Provjeri ${ime}`, onclick: () => uz(g, async () => { await isprobaj(adresa()); javi(`${ime} odgovara.`); }) }, "Provjeri"); return g; };
    // Ista adresa stoji i na popisu usluga koje se prate, pa se mijenja na oba mjesta
    const adresa = (o, k, ime, nastavak) => {
      const veze = P.grupa.flatMap(g => Object.keys(g.usluge).filter(i => g.usluge[i] === cista(o[k]) + nastavak).map(i => [g.usluge, i]));
      return h("input", { type: "url", value: o[k], "aria-label": `${ime}, adresa`, oninput: e => {
        o[k] = e.target.value.trim(); for (const [u, i] of veze) u[i] = cista(o[k]) + nastavak; promjena(); } });
    };
    const program = (o, k, ime, vrsta, ...jos) => siroko(redak(ime, "", adresa(o, k, ime, NASTAVAK[vrsta]), provjeri(ime, () => cista(o[k]) + NASTAVAK[vrsta]), ...jos));
    return [
      dodajProgram(),
      kutija("Programi", null,
        program(kal, "sonarr", "Sonarr", "sonarr"), kljuc("SONARR_API_KEY", "Sonarr, ključ", "U Sonarru: Settings, General"),
        program(kal, "radarr", "Radarr", "radarr"), kljuc("RADARR_API_KEY", "Radarr, ključ", "U Radarru: Settings, General"),
        program(P.zahtjevi, "seerr", "Seerr", "seerr"), kljuc("SEERR_API_KEY", "Seerr, ključ", "U Seerru: Settings, General, API Key"),
        program(s.nzbget, "adresa", "NZBGet", "nzbget", prekidac(s.nzbget, "ukljuceno", "NZBGet uključen"))),
      kutija("Seedboxovi", null,
        h("p.tiho.malo", {}, "qBittorrent mora dopustiti Pulseu ulaz bez lozinke: Options, WebUI, Bypass authentication for clients in whitelisted IP subnets, dodaj adresu Pulsea, npr. 192.0.2.50/32."),
        s.seedbox.length ? s.seedbox.map((b, i) => program(b, "adresa", b.ime, "seedbox", prekidac(b, "ukljuceno", `${b.ime} uključen`),
          ukloni(b.ime, () => { s.seedbox.splice(i, 1); prestaniPratiti(cista(b.adresa) + NASTAVAK.seedbox); }))) : h("p.tiho", {}, "Nema nijednog seedboxa.")),
      ...P.server.map((x, i) => kutija(x.ime, P.server.length > 1 && h("button.gumb.mali", { onclick: () => {
          if (confirm(`Ukloniti ${x.ime} iz Pulsea? Sam server ostaje kakav jest.`)) { P.server.splice(i, 1); osvjeziSadrzaj(); } } }, "Ukloni"),
        i === 0 && h("p.tiho.malo", {}, "S ovog servera Pulse uzima nove filmove i serije."),
        siroko(redak("Jellyfin", "", tekst(x, "jellyfin", `${x.ime} Jellyfin, adresa`), provjeri(x.ime, () => cista(x.jellyfin) + NASTAVAK.jellyfin))),
        siroko(redak("Glances", "Program koji šalje podatke o stroju", tekst(x, "glances", `${x.ime} Glances, adresa`), provjeri(`${x.ime} Glances`, () => cista(x.glances) + NASTAVAK.glances))),
        kljuc(`${x.ime}_JELLYFIN_KEY`, "Ključ", "U Jellyfinu: Dashboard, API Keys"),
        Object.keys(x.diskovi).map(d => siroko(red("Ime diska", d, tekst(x.diskovi, d)))))),
      kutija("Router i Discord", null,
        siroko(red("Adresa routera", "Alarmi se primaju samo s ove adrese", tekst(P.obavijesti, "router"))),
        kljuc("UNIFI_API_KEY", "Router, ključ", "Za stanje portova. UniFi Network, Integrations, Create New API Key"),
        kljuc("DISCORD_TOKEN", "Discord token bota", "Discord Developer Portal, Bot, Reset Token")),
      ...P.grupa.map(g => kutija(`Prati rade li: ${g.ime}`, null,
        h("p.tiho.malo", {}, "Pulse javi kad nešto s ovog popisa prestane odgovarati, a stanje se vidi na kartici na Discordu."),
        Object.entries(g.usluge).map(([i, a]) => redak(i, a, ukloni(i, () => delete g.usluge[i]))))),
      racun()];
  },
};

// Što se dopisuje na adresu da program bez prijave vrati JSON
const NASTAVAK = { sonarr: "/ping", radarr: "/ping", seerr: "/api/v1/status", nzbget: "/jsonrpc/version", seedbox: "/api/v2/transfer/info", jellyfin: "/System/Info/Public", glances: "/api/5/uptime", druga: "" };
const cista = a => a.trim().replace(/\/+$/, "");
const isprobaj = adresa => api("provjeri", { vrsta: "usluga", adresa });
const redak = (opis, napomena, ...polje) => h("div.red", {}, h("span.opis", {}, opis, napomena && h("div.tiho.malo", {}, napomena)), h("span.polje", {}, ...polje));
const prestaniPratiti = adresa => P.grupa.forEach(g => Object.keys(g.usluge).forEach(i => { if (g.usluge[i] === adresa) delete g.usluge[i]; }));

function kljuc(ime, naziv, gdje) {
  const polje = h("input", { type: "password", autocomplete: "off", placeholder: "Novi ključ", "aria-label": `${naziv}, novi ključ` });
  const gumb = h("button.gumb.mali", {}, "Zamijeni");
  const upisan = stanje?.kljucevi?.[ime];
  return h("form.red.siroko", { onsubmit: e => { e.preventDefault(); uz(gumb, async () => {
    if (izmijenjeno()) throw new Error("Prvo spremi promjene, pa upiši ključ.");
    await api("kljuc", { ime, vrijednost: polje.value.trim() }); polje.value = ""; javi(`${naziv}: novi ključ radi. Bot se ponovno pokreće.`); await cekajBota(); osvjeziSadrzaj(); }); } },
    h("span.opis", {}, naziv, h("div.tiho.malo", {}, upisan == null ? gdje : upisan ? `Upisan · ${gdje}` : `Nije upisan · ${gdje}`)),
    h("span.polje", {}, polje, gumb));
}

function dodajProgram() {
  const VRSTE = { seedbox: "Seedbox (qBittorrent)", jellyfin: "Jellyfin server", druga: "Drugi program" };
  const POMOC = { seedbox: "http://192.0.2.40:8080", jellyfin: "http://192.0.2.13:8096", druga: "http://192.0.2.30:9696/ping" };
  const vrsta = h("select", { "aria-label": "Što dodaješ", onchange: () => osvjezi() }, Object.entries(VRSTE).map(([k, v]) => h("option", { value: k }, v)));
  const ime = h("input", { type: "text", placeholder: "Ime", "aria-label": "Ime", required: true });
  const adr = h("input", { type: "url", "aria-label": "Adresa", required: true });
  const gl = h("input", { type: "url", placeholder: "Glances, http://…:61208", "aria-label": "Adresa Glancesa" });
  const gumb = h("button.gumb.glavni", {}, "Provjeri i dodaj"), savjet = h("p.tiho.malo");
  const osvjezi = () => { adr.placeholder = POMOC[vrsta.value]; gl.hidden = vrsta.value !== "jellyfin"; gl.required = !gl.hidden;
    savjet.textContent = { seedbox: "Prvo u qBittorrentu dopusti adresu Pulsea bez lozinke.", jellyfin: "Na serveru mora raditi Glances. Ime bez razmaka i kvačica, npr. Server3. Ključ upisuješ nakon spremanja.",
      druga: "Pulse prati radi li. Prowlarr i slični imaju adresu koja završava s /ping." }[vrsta.value]; };
  osvjezi();
  return kutija("Dodaj program", null, savjet, h("form.dodaj", { onsubmit: e => { e.preventDefault(); uz(gumb, async () => {
    const v = vrsta.value, i = ime.value.trim(), a = v === "druga" ? adr.value.trim() : cista(adr.value), seed = P.obavijesti.skidanje.seedbox;
    const zauzeto = [...P.server.map(x => x.ime), ...seed.map(b => b.ime), ...P.grupa.flatMap(g => Object.keys(g.usluge))];
    if (!i) throw new Error("Upiši ime.");
    if (zauzeto.some(x => x.toLowerCase() === i.toLowerCase())) throw new Error("To ime već postoji.");
    if (v === "jellyfin" && !/^[A-Za-z0-9_]{1,20}$/.test(i)) throw new Error("Ime servera: samo slova bez kvačica, brojke i _");
    if (v === "seedbox" && seed.some(b => cista(b.adresa) === a)) throw new Error("Taj seedbox već imaš.");
    await isprobaj(a + NASTAVAK[v]).catch(x => { throw new Error(v === "seedbox" ? `${x.message}. Provjeri adresu i dopušta li qBittorrent adresu Pulsea bez lozinke.` : x.message); });
    if (v === "jellyfin") {
      const g = cista(gl.value);
      await isprobaj(g + NASTAVAK.glances).catch(x => { throw new Error(`Glances: ${x.message}`); });
      P.server.push({ ime: i, jellyfin: a, glances: g, diskovi: {} });
    } else {
      if (v === "seedbox") seed.push({ ime: i, adresa: a, ukljuceno: true });
      if (!P.grupa.length) P.grupa.push({ ime: "Programi", usluge: {} });
      P.grupa[0].usluge[i] = a + NASTAVAK[v];
    }
    osvjeziSadrzaj(); javi(`${i} odgovara i dodan je. Još klikni Spremi.`); }); } }, vrsta, ime, adr, gl, gumb));
}

// Prijava u dva koraka: ime i lozinka, pa skeniranje i potvrda kodom
function racun() {
  const okvir = h("section.kutija.staklo", {}, h("header", {}, h("h2", {}, "Prijava u dva koraka")));
  const polje = (naziv, e) => siroko(h("label.red", {}, h("span.opis", {}, naziv), h("span.polje", {}, e)));
  const crtaj_ = ukljuceno => {
    const ime = h("input", { type: "text", autocomplete: "username", autocapitalize: "none", required: true });
    const loz = h("input", { type: "password", autocomplete: "current-password", required: true });
    const stari = ukljuceno && poljeKoda("stari");
    const dalje = h("button.gumb.glavni", {}, ukljuceno ? "Poveži drugi mobitel" : "Nastavi");
    okvir.replaceChildren(h("header", {}, h("h2", {}, "Prijava u dva koraka"), h("span.znacka", {}, h("span.tocka" + (ukljuceno ? "" : ".lose")), ukljuceno ? "Uključena" : "Isključena")),
      h("p.tiho.malo", {}, ukljuceno ? "Za prijavu trebaju korisničko ime, lozinka i kod s mobitela. Uređaj koji zapamtiš ne traži kod 7 dana. Ovdje možeš promijeniti ime ili povezati novi mobitel, a time se zaboravljaju svi zapamćeni uređaji."
        : "Uz korisničko ime i lozinku trebat će i kod iz aplikacije Google Authenticator."),
      h("form", { onsubmit: e => { e.preventDefault(); uz(dalje, async () => skeniraj(await api("dvokorak", { korisnik: ime.value, lozinka: loz.value, kod: stari?.value }))); } },
        polje("Korisničko ime", ime), polje("Lozinka za Pulse", loz), stari && polje("Sadašnji kod s mobitela", stari), h("div.dodaj", {}, dalje)));
  };
  const skeniraj = ({ slika, tajna }) => {
    const kod = poljeKoda("novi-kod"), gumb = h("button.gumb.glavni", {}, "Potvrdi");
    okvir.replaceChildren(h("header", {}, h("h2", {}, "Poveži mobitel")),
      h("p", {}, "U aplikaciji Google Authenticator odaberi plus, pa Skeniraj QR kod. Zatim upiši kod koji pokaže."),
      h("img.qr", { src: slika, alt: "QR kod za Google Authenticator" }),
      h("details", {}, h("summary.tiho", {}, "Ne mogu skenirati"), h("p", {}, "Upiši ovaj ključ ručno: ", h("code", {}, tajna.match(/.{4}/g).join(" ")))),
      h("form", { onsubmit: e => { e.preventDefault(); uz(gumb, async () => {
        await api("dvokorak/potvrdi", { kod: kod.value }); crtaj_(true); javi("Prijava u dva koraka je uključena."); }); } },
        polje("Kod s mobitela", kod), h("div.dodaj", {}, gumb, h("button.gumb", { type: "button", onclick: osvjeziSadrzaj }, "Odustani"))));
    kod.focus();
  };
  fetch("/api/ja").then(o => o.json()).then(d => crtaj_(d.kod));
  return okvir;
}

// ---------- pozadina
async function pozadina() {
  let popis = [], i = 0;
  const okvir = document.getElementById("pozadina");
  const iduca = async () => {
    if (document.hidden || !popis.length) return;
    const img = h("img", { alt: "", src: "/api/pozadina/" + popis[i++ % popis.length] });
    try { await img.decode(); } catch { return; }
    const stare = [...okvir.children];
    okvir.append(img); img.getBoundingClientRect(); img.classList.add("vidi");
    setTimeout(() => stare.forEach(s => s.remove()), 2600);
  };
  const ucitaj = async () => { if (!popis.length) { popis = await api("pozadine").catch(() => []); iduca(); } };
  await ucitaj();
  satovi.push(setInterval(iduca, 14000), setInterval(ucitaj, 60000));
}

async function ucitajPostavke() { ({ postavke: P, ponuda } = await api("postavke")); izvorno = JSON.stringify(P); }
async function pokreni() {
  await ucitajPostavke();
  satovi.forEach(clearInterval); satovi = [setInterval(ucitajStanje, 15000)];
  crtaj(); ucitajStanje(); pozadina();
}
addEventListener("beforeunload", e => { if (P && izmijenjeno()) e.preventDefault(); });
fetch("/api/ja").then(o => o.json()).then(d => d.prijavljen ? pokreni() : prijava());
