import { api, date, download, formDialog, h, period, showError, startApp, table } from "./core.js";
import { resultView } from "./results.js";

const TYPES = [["single_choice", "QCM à réponse unique"], ["multiple_choice", "QCM à réponses multiples"],
  ["true_false", "Vrai ou faux"], ["short_answer", "Réponse courte"]];
const badge = (on, yes = "Actif", no = "Inactif") => h("span", { class: `badge ${on ? "ok" : "ko"}` }, on ? yes : no);
let refresh = () => {};
let me;
const principal = () => me.role === "super_admin";
const ROLES = { admin: "Admin", school_admin: "Super admin" };
let page;

const button = (label, onclick, kind = "secondary") => h("button", {
  class: kind,
  onclick: async () => { try { await onclick(); } catch (error) { showError(page, error); } },
}, label);

async function remove(path, what) {
  if (!confirm(`Supprimer ${what} ? Cette action est définitive.`)) return;
  await api(path, { method: "DELETE" });
  await refresh();
}

function edit(title, path, row, fields, extra = {}, transform = (v) => v) {
  const filled = fields.map((f) => ({ ...f, value: row ? row[f.name] : f.value }));
  formDialog(title, filled, async (values) => {
    await api(row ? `${path}/${row.id}` : path, {
      method: row ? "PATCH" : "POST", body: transform({ ...values, ...extra }),
    });
    await refresh();
  });
}

const heading = (title, ...actions) => h("div", { class: "actions between" }, h("h1", {}, title), h("div", { class: "actions" }, actions));
const actions = (...items) => h("div", { class: "actions" }, items);

async function dashboard(view) {
  const d = await api("/admin/dashboard");
  view.append(heading("Tableau de bord"),
    h("div", { class: "grid" }, [["establishments", "établissements"], ["ecues", "ECUE"], ["lessons", "leçons"],
      ["questions", "questions"], ["students", "étudiants"], ["attempts", "tentatives"]]
      .map(([k, label]) => h("div", { class: "card stat" }, h("strong", {}, d[k]), label))),
    h("h2", {}, "Dernières activités"),
    table(["Date", "Action", "Détails"], d.recent.map((x) => [date(x.at), x.action, x.details])));
}

async function establishments(view) {
  const fields = [
    { name: "code", label: "Code", required: true },
    { name: "name", label: "Nom", required: true },
    { name: "is_active", label: "Actif", type: "checkbox", value: true },
  ];
  const clean = ({ code, name, is_active }) => ({ code, name, is_active });
  const rows = await api("/admin/establishments");
  view.append(
    heading("Établissements", principal() && button("Ajouter", () => edit("Nouvel établissement", "/admin/establishments", null, fields, {}, clean), "")),
    table(["Code", "Nom", "État", "Actions"], rows.map((r) => [r.code, r.name, badge(r.is_active), principal() && actions(
      button("Modifier", () => edit("Modifier l'établissement", "/admin/establishments", r, fields, {}, clean)),
      button("Supprimer", () => remove(`/admin/establishments/${r.id}`, r.name), "danger"))])));
}

async function ecues(view) {
  const [rows, schools] = await Promise.all([api("/admin/ecues"), api("/admin/establishments")]);
  const fields = (row) => [
    { name: "establishment_id", label: "Établissement", type: "select", options: schools.map((s) => [s.id, s.name]), disabled: !!row },
    { name: "code", label: "Code ECUE", required: true },
    { name: "title", label: "Intitulé", required: true },
    { name: "description", label: "Description", type: "textarea" },
    { name: "level", label: "Niveau (ex. Licence 1)" },
    { name: "semester", label: "Semestre (ex. S1)" },
    { name: "is_active", label: "Actif", type: "checkbox", value: true },
  ];
  const form = (title, row) => edit(title, "/admin/ecues", row, fields(row), {},
    (v) => ({ ...v, establishment_id: Number(v.establishment_id) }));
  view.append(
    heading("ECUE", button("Ajouter", () => {
      if (!schools.length) throw new Error("Créez d'abord un établissement.");
      form("Nouvel ECUE", null);
    }, "")),
    table(["Code", "Intitulé", "Établissement", "Leçons", "État", "Actions"], rows.map((r) => [
      r.code, r.title, r.establishment, r.lesson_count, badge(r.is_active), actions(
        h("a", { class: "button", href: `#/lecons/${r.id}` }, "Leçons"),
        button("Modifier", () => form("Modifier l'ECUE", r)),
        button("Supprimer", () => remove(`/admin/ecues/${r.id}`, r.code), "danger"))])));
}

const lessonFields = [
  { name: "code", label: "Code de la leçon (ex. INF101-COURS-01)", required: true },
  { name: "title", label: "Titre", required: true },
  { name: "position", label: "Ordre", type: "number", value: 1, min: 1, required: true },
  { name: "max_attempts", label: "Tentatives autorisées (vide = illimité)", type: "number", min: 1 },
  { name: "duration_minutes", label: "Chrono général en minutes (vide = aucun)", type: "number", min: 1, max: 600 },
  { name: "opens_at", label: "Ouverture (vide = tout de suite)", type: "datetime-local" },
  { name: "closes_at", label: "Fermeture (vide = jamais)", type: "datetime-local" },
  { name: "question_count", label: "Questions tirées par entraînement (vide = toutes)", type: "number", min: 1 },
  { name: "shuffle_questions", label: "Tirage aléatoire des questions", type: "checkbox", value: true },
  { name: "shuffle_options", label: "Mélanger les propositions", type: "checkbox", value: true },
  { name: "show_explanations", label: "Afficher les explications après validation", type: "checkbox", value: true },
  { name: "is_active", label: "Active", type: "checkbox", value: true },
];

async function lessons(view, ecueId) {
  const [all, rows] = await Promise.all([api("/admin/ecues"), api(`/admin/lessons${ecueId ? `?ecue_id=${ecueId}` : ""}`)]);
  const filter = h("select", { onchange: (e) => { location.hash = `#/lecons/${e.target.value}`; } },
    h("option", { value: "" }, "Tous les ECUE"),
    all.map((e) => h("option", { value: e.id }, `${e.code} – ${e.establishment}`)));
  filter.value = ecueId || "";
  const fields = lessonFields;
  view.append(
    heading("Leçons", button("Ajouter", () => {
      if (!ecueId) throw new Error("Choisissez d'abord un ECUE dans la liste.");
      edit("Nouvelle leçon", "/admin/lessons", null, fields, { ecue_id: Number(ecueId) });
    }, "")),
    h("div", { class: "filters" }, filter),
    table(["ECUE", "Ordre", "Code", "Titre", "Questions actives", "Période", "État", "Actions"], rows.map((r) => [
      `${r.ecue_code} (${r.establishment})`, r.position, r.code, r.title, `${r.active_questions}/${r.total_questions}`, period(r) || "Toujours",
      badge(r.is_active, "Active", "Inactive"), actions(
        h("a", { class: "button", href: `#/questions/${r.id}` }, "Questions"),
        h("a", { class: "button secondary", href: `#/import/${r.id}` }, "Importer"),
        button("Modifier", () => edit("Modifier la leçon", "/admin/lessons", r, fields, { ecue_id: r.ecue_id })),
        button("Supprimer", () => remove(`/admin/lessons/${r.id}`, r.title), "danger"))])));
}

// Saisie d'une question : une proposition par ligne, « * » devant les bonnes réponses.
function questionForm(lessonId, q) {
  const choice = q && ["single_choice", "multiple_choice"].includes(q.type);
  const lines = !q ? "" : choice
    ? q.options.map((o) => `${q.correct_answers.includes(o.id) ? "*" : ""}${o.text}`).join("\n")
    : q.correct_answers.map((v) => (v === true ? "vrai" : v === false ? "faux" : v)).join("\n");
  formDialog(q ? "Modifier la question" : "Nouvelle question", [
    { name: "type", label: "Type", type: "select", options: TYPES, value: q?.type },
    { name: "statement", label: "Énoncé", type: "textarea", value: q?.statement, required: true },
    { name: "answers", type: "textarea", value: lines, required: true,
      label: "Réponses (QCM : une proposition par ligne, * devant les bonnes ; vrai/faux : vrai ou faux ; réponse courte : une réponse acceptée par ligne)" },
    { name: "explanation", label: "Explication", type: "textarea", value: q?.explanation },
    { name: "points", label: "Points", type: "number", step: "0.01", value: q?.points ?? 1, required: true },
    { name: "time_limit_seconds", label: "Chrono en secondes (vide = aucun)", type: "number", min: 5, max: 3600, value: q?.time_limit_seconds ?? "" },
    { name: "is_active", label: "Active", type: "checkbox", value: q?.is_active ?? true },
  ], async ({ answers, ...v }) => {
    const rows = answers.split("\n").map((s) => s.trim()).filter(Boolean);
    let options = [];
    let correct = rows;
    if (v.type === "true_false") {
      correct = rows.map((r) => ({ vrai: true, faux: false })[r.toLowerCase()] ?? r);
    } else if (v.type !== "short_answer") {
      options = rows.map((r, i) => ({ id: String.fromCharCode(65 + i), text: r.replace(/^\*\s*/, "") }));
      correct = options.filter((_, i) => rows[i].startsWith("*")).map((o) => o.id);
    }
    await api(q ? `/admin/questions/${q.id}` : `/admin/lessons/${lessonId}/questions`, {
      method: q ? "PATCH" : "POST", body: { ...v, options, correct_answers: correct },
    });
    await refresh();
  });
}

async function questions(view, lessonId) {
  const rows = await api(`/admin/lessons/${lessonId}/questions`);
  view.append(
    heading("Questions de la leçon",
      h("a", { class: "button secondary", href: "#/lecons" }, "Retour"),
      button("Exporter en JSON", async () => {
        const data = await api(`/admin/lessons/${lessonId}/export`);
        download(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }), `${data.lesson_code}.json`);
      }),
      h("a", { class: "button secondary", href: `#/import/${lessonId}` }, "Importer"),
      button("Ajouter", () => questionForm(lessonId), "")),
    table(["Énoncé", "Type", "Points", "Chrono", "État", "Actions"], rows.map((q) => [
      q.statement, Object.fromEntries(TYPES)[q.type], q.points, q.time_limit_seconds ? `${q.time_limit_seconds} s` : "—", badge(q.is_active, "Active", "Inactive"), actions(
        button("Modifier", () => questionForm(lessonId, q)),
        button("Supprimer", () => remove(`/admin/questions/${q.id}`, "cette question"), "danger"))])));
}

async function imports(view, lessonId) {
  const rows = await api("/admin/lessons");
  const lesson = h("select", {}, h("option", { value: "" }, "Choisir la leçon…"),
    rows.map((r) => h("option", { value: r.id }, `${r.establishment} › ${r.ecue_code} › ${r.code} – ${r.title}`)));
  lesson.value = lessonId || "";
  const mode = h("select", {}, h("option", { value: "append" }, "Ajouter aux questions existantes"),
    h("option", { value: "replace" }, "Remplacer toute la banque de la leçon"));
  const file = h("input", { type: "file", accept: ".json,application/json" });
  const output = h("div");
  const body = () => {
    if (!lesson.value || !file.files[0]) throw new Error("Choisissez une leçon et un fichier.");
    const data = new FormData();
    data.append("lesson_id", lesson.value);
    data.append("mode", mode.value);
    data.append("file", file.files[0]);
    return data;
  };
  [lesson, mode, file].forEach((el) => el.addEventListener("change", () => output.replaceChildren()));
  const preview = button("Valider et prévisualiser", async () => {
    page.querySelector(":scope > .error")?.remove();
    output.replaceChildren();
    const r = await api("/admin/imports/preview", { method: "POST", body: body() });
    const ok = r.valid_count && !r.invalid.length;
    output.append(
      h("p", { class: ok ? "notice" : "error" },
        `${r.valid_count} valide(s), ${r.invalid.length} invalide(s), ${r.duplicates.length} doublon(s) ignoré(s).`),
      ...r.invalid.map((x) => h("p", { class: "error" }, `Question ${x.number} : ${x.errors.join(" ")}`)),
      table(["Type", "Énoncé", "Réponse(s)", "Points", "Chrono"], r.preview.map((q) => [
        Object.fromEntries(TYPES)[q.type], q.statement, q.correct_answers.join(", "), q.points, q.time_limit_seconds ? `${q.time_limit_seconds} s` : "—"])),
      ok ? actions(button("Confirmer l'importation", async () => {
        if (mode.value === "replace" && !confirm("Toutes les questions actuelles de la leçon seront remplacées. Continuer ?")) return;
        const done = await api("/admin/imports/confirm", { method: "POST", body: body() });
        output.replaceChildren(h("p", { class: "notice" }, `${done.imported} question(s) importée(s).`));
      }, "")) : "");
  }, "");
  view.append(heading("Importer des questions (JSON)"),
    h("div", { class: "card" }, h("label", {}, "Leçon", lesson), h("label", {}, "Mode", mode),
      h("label", {}, "Fichier JSON", file), h("p"), preview),
    output);
}

async function examForm(exam) {
  const [allEcues, allLessons] = await Promise.all([api("/admin/ecues"), api("/admin/lessons")]);
  if (!allEcues.length) throw new Error("Créez d'abord un ECUE.");
  const counts = new Map((exam?.parts ?? []).map((p) => [p.lesson_id, p.question_count]));
  const parts = h("div");
  const fields = [
    { name: "ecue_id", label: "ECUE", type: "select", disabled: !!exam,
      options: allEcues.map((e) => [e.id, `${e.code} – ${e.establishment}`]) },
    { name: "title", label: "Titre", required: true },
    { name: "description", label: "Description", type: "textarea" },
    { name: "duration_minutes", label: "Chrono général en minutes (vide = aucun)", type: "number", min: 1, max: 600 },
    { name: "opens_at", label: "Ouverture (vide = tout de suite)", type: "datetime-local" },
    { name: "closes_at", label: "Fermeture (vide = jamais)", type: "datetime-local" },
    { name: "max_attempts", label: "Tentatives autorisées (vide = illimité)", type: "number", min: 1 },
    { name: "shuffle_questions", label: "Mélanger les questions", type: "checkbox", value: true },
    { name: "shuffle_options", label: "Mélanger les réponses", type: "checkbox", value: true },
    { name: "show_correction", label: "Afficher la correction détaillée", type: "checkbox", value: true },
    { name: "is_published", label: "Publié (visible par les étudiants)", type: "checkbox", value: false },
  ].map((f) => ({ ...f, value: exam ? exam[f.name] : f.value }));
  let inputs;
  const draw = () => parts.replaceChildren(h("h3", {}, "Nombre de questions par leçon (0 = exclue)"),
    ...allLessons.filter((l) => l.ecue_id === Number(inputs.ecue_id.value)).map((l) => h("label", {},
      `${l.title} (${l.active_questions} disponible(s))`,
      h("input", { type: "number", min: 0, max: l.active_questions, value: counts.get(l.id) ?? 0,
        "data-lesson": l.id, oninput: (e) => counts.set(l.id, Number(e.target.value)) }))));
  const dialog = formDialog(exam ? "Modifier l'examen" : "Nouvel examen", fields, async (v) => {
    const chosen = [...parts.querySelectorAll("input")].filter((i) => Number(i.value) > 0)
      .map((i) => ({ lesson_id: Number(i.dataset.lesson), question_count: Number(i.value) }));
    if (!chosen.length) throw new Error("Indiquez au moins une question dans une leçon.");
    await api(exam ? `/admin/exams/${exam.id}` : "/admin/exams", {
      method: exam ? "PATCH" : "POST", body: { ...v, ecue_id: Number(v.ecue_id), parts: chosen },
    });
    await refresh();
  });
  inputs = dialog.inputs;
  dialog.form.lastElementChild.before(parts);
  inputs.ecue_id.addEventListener("change", () => { counts.clear(); draw(); });
  draw();
}

async function exams(view) {
  const rows = await api("/admin/exams");
  view.append(heading("Examens", button("Ajouter", () => examForm(), "")),
    table(["Titre", "ECUE", "Questions", "Période", "État", "Actions"], rows.map((r) => [
      r.title, `${r.ecue_code} (${r.establishment})`, r.question_count,
      period(r) || "Toujours", badge(r.is_published, "Publié", "Brouillon"),
      actions(button("Modifier", () => examForm(r)),
        button("Supprimer", () => remove(`/admin/exams/${r.id}`, r.title), "danger"))])));
}

async function students(view) {
  const list = h("div");
  const search = h("input", { type: "search", placeholder: "Nom ou e-mail", onchange: () => load() });
  async function load() {
    const rows = await api(`/admin/students?search=${encodeURIComponent(search.value)}`);
    list.replaceChildren(table(["Nom", "E-mail", "Établissement", "État", "Actions"], rows.map((r) => [
      r.full_name, r.email, r.establishment, badge(r.is_active), actions(
        button(r.is_active ? "Désactiver" : "Activer", async () => {
          await api(`/admin/students/${r.id}/toggle`, { method: "POST" });
          await load();
        }),
        button("Réinitialiser l'accès", async () => {
          if (!confirm(`Générer un nouveau mot de passe pour ${r.full_name} ?`)) return;
          const result = await api(`/admin/students/${r.id}/reset-password`, { method: "POST" });
          prompt("Mot de passe temporaire (affiché une seule fois) :", result.temporary_password);
        }))])));
  }
  view.append(heading("Étudiants"), h("div", { class: "filters" }, search), list);
  await load();
}

async function admins(view) {
  const [rows, schools] = await Promise.all([api("/admin/admins"), api("/admin/establishments")]);
  const form = (row) => {
    const account = row ? [] : [
      { name: "full_name", label: "Nom complet", required: true },
      { name: "email", label: "Adresse e-mail", type: "email", required: true },
      { name: "password", label: "Mot de passe (10 caractères min.)", type: "password", required: true },
    ];
    const role = principal() ? [{ name: "role", label: "Rôle", type: "select", value: row?.role ?? "admin",
      options: [["admin", "Admin (gère ses établissements)"], ["school_admin", "Super admin (peut aussi créer des admins)"]] }] : [];
    const boxes = schools.map((s) => ({ name: `school_${s.id}`, label: `Établissement : ${s.name}`, type: "checkbox",
      value: row ? row.establishment_ids.includes(s.id) : schools.length === 1 }));
    formDialog(row ? `Droits de ${row.full_name}` : "Nouvel administrateur", [...account, ...role, ...boxes], async (values) => {
      const body = { role: values.role ?? "admin", establishment_ids: schools.filter((s) => values[`school_${s.id}`]).map((s) => s.id) };
      if (!body.establishment_ids.length) throw new Error("Cochez au moins un établissement.");
      for (const f of account) body[f.name] = values[f.name];
      await api(row ? `/admin/admins/${row.id}` : "/admin/admins", { method: row ? "PATCH" : "POST", body });
      await refresh();
    });
  };
  view.append(
    heading("Administrateurs", button("Ajouter", () => {
      if (!schools.length) throw new Error("Aucun établissement disponible.");
      form(null);
    }, "")),
    table(["Nom", "E-mail", "Rôle", "Établissements", "État", "Actions"], rows.map((r) => [
      r.full_name, r.email, ROLES[r.role], r.establishments.join(", ") || "Aucun", badge(r.is_active), actions(
        button("Modifier", () => form(r)),
        button(r.is_active ? "Désactiver" : "Activer", async () => {
          await api(`/admin/admins/${r.id}/toggle`, { method: "POST" });
          await refresh();
        }),
        button("Réinitialiser l'accès", async () => {
          if (!confirm(`Générer un nouveau mot de passe pour ${r.full_name} ?`)) return;
          const result = await api(`/admin/admins/${r.id}/reset-password`, { method: "POST" });
          prompt("Mot de passe temporaire (affiché une seule fois) :", result.temporary_password);
        }))])));
}

async function results(view) {
  const [schools, allEcues] = await Promise.all([api("/admin/establishments"), api("/admin/ecues")]);
  const select = (label, options) => h("select", { "aria-label": label, onchange: () => load() },
    h("option", { value: "" }, label), options.map(([v, t]) => h("option", { value: v }, t)));
  const school = select("Tous les établissements", schools.map((s) => [s.id, s.name]));
  const ecue = select("Tous les ECUE", allEcues.map((e) => [e.id, `${e.code} – ${e.establishment}`]));
  const mode = select("Tous les modes", [["training", "Entraînement"], ["exam", "Examen"]]);
  const list = h("div");
  const query = () => new URLSearchParams(Object.entries({
    establishment_id: school.value, ecue_id: ecue.value, mode: mode.value }).filter(([, v]) => v)).toString();
  async function load() {
    const rows = await api(`/admin/results?${query()}`);
    list.replaceChildren(table(["Étudiant", "ECUE", "Intitulé", "Mode", "Date", "Note", "Actions"], rows.map((r) => [
      `${r.student} (${r.establishment})`, r.ecue_code, r.title, r.mode === "exam" ? "Examen" : "Entraînement",
      date(r.started_at), r.status === "in_progress" ? "En cours" : `${r.score_20}/20`,
      actions(h("a", { class: "button secondary", href: `#/tentative/${r.id}` }, "Détail"),
        button("Supprimer", async () => {
          if (!confirm("Supprimer cette tentative ? L'étudiant en récupère une.")) return;
          await api(`/admin/attempts/${r.id}`, { method: "DELETE" });
          await load();
        }, "danger"))])));
  }
  view.append(heading("Résultats", button("Exporter en CSV", async () => {
    const response = await api(`/admin/results.csv?${query()}`, { raw: true });
    download(await response.blob(), "resultats.csv");
  }, "")), h("div", { class: "filters" }, school, ecue, mode), list);
  await load();
}

async function history(view) {
  const d = await api("/admin/logs");
  view.append(heading("Historique"),
    table(["Date", "Par", "Action", "Détails"], d.actions.map((x) => [date(x.at), x.by, x.action, x.details])),
    h("h2", {}, "Imports JSON"),
    table(["Date", "Fichier", "Mode", "Statut", "Importées", "Doublons", "Invalides"], d.imports.map((x) => [
      date(x.created_at), x.filename, x.mode, x.status === "success" ? "Réussi" : "Refusé",
      x.imported, x.skipped, x.invalid])));
}

const PAGES = { accueil: dashboard, etablissements: establishments, ecues, lecons: lessons, questions,
  import: imports, administrateurs: admins, examens: exams, etudiants: students, resultats: results, historique: history };

startApp("admin", (user) => [["#/accueil", "Tableau de bord"], ...((me = user).role !== "admin" ? [["#/administrateurs", "Administrateurs"]] : []), ["#/etablissements", "Établissements"], ["#/ecues", "ECUE"],
  ["#/lecons", "Leçons"], ["#/import", "Import JSON"], ["#/examens", "Examens"], ["#/etudiants", "Étudiants"],
  ["#/resultats", "Résultats"], ["#/historique", "Historique"]],
async ([name, id], view, route) => {
  refresh = route;
  page = view;
  if (name === "tentative") {
    const attempt = await api(`/admin/attempts/${id}`);
    view.append(h("p", {}, h("a", { href: "#/resultats" }, "← Retour"), ` · ${attempt.student}`));
    if (attempt.status === "in_progress") view.append(h("p", { class: "card" }, "Tentative en cours."));
    else view.append(...[resultView(attempt)].flat(3).filter(Boolean));
  } else await (PAGES[name] || dashboard)(view, id);
});
