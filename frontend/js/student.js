import { api, date, h, period, showError, startApp, table } from "./core.js";
import { resultView } from "./results.js";

let cleanup = () => {};

const attemptsText = (x) =>
  x.max_attempts ? `Tentatives : ${x.attempts_used}/${x.max_attempts}` : `Tentatives : ${x.attempts_used} (illimitées)`;

function startButton(view, path, x, label) {
  const exhausted = !x.in_progress && x.max_attempts && x.attempts_used >= x.max_attempts;
  const unavailable = !x.in_progress && x.window !== "open";
  return h("button", {
    disabled: unavailable || exhausted || !x.question_count,
    onclick: async (event) => {
      if (x.duration_minutes && !x.in_progress
        && !confirm(`Le chrono de ${x.duration_minutes} minutes démarre immédiatement. Commencer ?`)) return;
      event.target.disabled = true;
      try {
        const attempt = await api(path, { method: "POST" });
        location.hash = `#/tentative/${attempt.id}`;
      } catch (error) {
        event.target.disabled = false;
        showError(view, error);
      }
    },
  }, x.in_progress ? "Reprendre" : x.window === "upcoming" ? "Pas encore ouvert" : x.window === "closed" ? "Fermé" : exhausted ? "Tentatives épuisées" : label);
}

const attemptRows = (rows) => table(["ECUE", "Intitulé", "Mode", "Date", "Note", ""], rows.map((a) => [
  a.ecue_code, a.title, a.mode === "exam" ? "Examen" : "Entraînement", date(a.started_at),
  a.status === "in_progress" ? "En cours" : `${a.score_20}/20`,
  h("a", { href: `#/tentative/${a.id}` }, a.status === "in_progress" ? "Reprendre" : "Voir"),
]));

async function home(view) {
  const [ecues, attempts] = await Promise.all([api("/ecues"), api("/attempts")]);
  const done = attempts.filter((a) => a.status !== "in_progress");
  const average = done.length ? (done.reduce((s, a) => s + a.score_20, 0) / done.length).toFixed(1) : "—";
  const lessons = new Set(done.filter((a) => a.mode === "training").map((a) => `${a.ecue_code}|${a.title}`));
  const total = ecues.reduce((s, e) => s + e.lesson_count, 0);
  view.append(
    h("h1", {}, "Mes entraînements"),
    h("div", { class: "grid" },
      h("div", { class: "card stat" }, h("strong", {}, done.length), "tentative(s) terminée(s)"),
      h("div", { class: "card stat" }, h("strong", {}, average), "moyenne sur 20"),
      h("div", { class: "card stat" }, h("strong", {}, `${Math.min(lessons.size, total)}/${total}`), "leçon(s) travaillée(s)",
        h("progress", { max: total || 1, value: lessons.size }))),
    h("h2", {}, "Mes ECUE"), ecueCards(ecues),
    h("h2", {}, "Dernières tentatives"), attemptRows(attempts.slice(0, 5)));
}

const ecueCards = (ecues) => ecues.length
  ? h("div", { class: "grid" }, ecues.map((e) => h("div", { class: "card" },
      h("h3", {}, e.title),
      h("p", { class: "muted" }, [e.code, e.level, e.semester].filter(Boolean).join(" · ")),
      h("p", {}, `${e.lesson_count} leçon(s)`),
      h("div", { class: "actions" }, h("a", { class: "button", href: `#/ecue/${e.id}` }, "Ouvrir")))))
  : h("p", { class: "card muted" }, "Aucun ECUE disponible pour votre établissement.");

async function ecuePage(view, id) {
  const e = await api(`/ecues/${id}`);
  view.append(
    h("h1", {}, e.title), h("p", { class: "muted" }, `${e.code} ${e.description}`),
    h("h2", {}, "Entraînement par leçon"),
    h("div", { class: "grid" }, e.lessons.map((x) => h("div", { class: "card" },
      h("h3", {}, `${x.position}. ${x.title}`),
      h("p", { class: "muted" }, `${x.question_count} question(s) · ${x.duration_minutes ? `${x.duration_minutes} min · ` : ""}${attemptsText(x)}`),
      period(x) && h("p", { class: "muted" }, period(x)),
      h("div", { class: "actions" }, startButton(view, `/lessons/${x.id}/attempts`, x, "S'entraîner"))))),
    h("h2", {}, "Examens"),
    e.exams.length
      ? h("div", { class: "grid" }, e.exams.map((x) => h("div", { class: "card" },
          h("h3", {}, x.title), h("p", {}, x.description),
          h("p", { class: "muted" }, `${x.question_count} question(s) · ${x.duration_minutes ? `${x.duration_minutes} min · ` : ""}${attemptsText(x)}`),
          period(x) && h("p", { class: "muted" }, period(x)),
          h("div", { class: "actions" }, startButton(view, `/exams/${x.id}/attempts`, x, "Commencer l'examen")))))
      : h("p", { class: "card muted" }, "Aucun examen publié."));
}

function player(view, attempt) {
  const answers = new Map(attempt.questions.map((q) => [q.id, q.answer ?? []]));
  // Échéances calculées à partir du serveur, qui reste seul juge du temps.
  const ends = new Map();
  const start = (q) => {
    if (q.remaining_seconds !== null) ends.set(q.id, performance.now() + q.remaining_seconds * 1000);
  };
  attempt.questions.forEach(start);
  const left = (q) => (ends.has(q.id) ? Math.max(0, Math.ceil((ends.get(q.id) - performance.now()) / 1000)) : null);
  const over = (q) => left(q) === 0;

  let index = Math.max(0, attempt.questions.findIndex((q) => !over(q)));
  let closed = false;
  let pending = null;
  let advance = null;
  const dirty = new Set();
  const status = h("p", { class: "muted", role: "status" });
  const timer = h("span", { class: "timer" });
  const total = h("span", { class: "timer" });
  const box = h("div");

  const payload = (ids) => ({ answers: [...ids].map((id) => ({ question_id: id, answer: answers.get(id) })) });
  async function save() {
    clearTimeout(pending);
    if (closed || !dirty.size) return;
    const ids = [...dirty];
    dirty.clear();
    try {
      await api(`/attempts/${attempt.id}/answers`, { method: "PUT", body: payload(ids) });
      status.textContent = "Réponses enregistrées.";
    } catch (error) {
      ids.forEach((id) => dirty.add(id));
      status.textContent = `Non enregistré : ${error.message}`;
    }
  }
  function set(id, value) {
    answers.set(id, value);
    dirty.add(id);
    clearTimeout(pending);
    pending = setTimeout(save, 600);
    numbers();
  }
  async function finish(automatic = false) {
    if (closed) return;
    const unseen = attempt.questions.filter((q) => q.locked).length;
    const empty = attempt.questions.filter((q) => !answers.get(q.id).length).length;
    const warning = `${empty ? `${empty} question(s) sans réponse. ` : ""}${unseen ? `${unseen} question(s) chronométrée(s) jamais ouverte(s). ` : ""}`;
    if (automatic !== true && !confirm(`${warning}Valider définitivement ?`)) return;
    closed = true;
    clearTimeout(pending);
    try {
      await api(`/attempts/${attempt.id}/submit`, { method: "POST", body: payload(answers.keys()) });
      cleanup();
      location.hash = `#/tentative/${attempt.id}/resultat`;
    } catch (error) {
      closed = false;
      showError(view, error);
    }
  }
  // Le chrono d'une question démarre tout seul à son affichage.
  async function open(q) {
    if (q.opening || closed) return;
    q.opening = true;
    q.failed = false;
    try {
      Object.assign(q, await api(`/attempts/${attempt.id}/questions/${q.id}/open`, { method: "POST" }));
      answers.set(q.id, q.answer ?? []);
      start(q);
      draw();
    } catch (error) {
      q.failed = true;
      showError(view, error);
      draw();
    } finally {
      q.opening = false;
    }
  }

  const bar = h("progress", { max: attempt.questions.length });
  const strip = h("div", { class: "numbers" });
  function go(i) {
    clearTimeout(advance);
    save();
    index = i;
    draw();
  }
  function numbers() {
    bar.value = attempt.questions.filter((q) => answers.get(q.id).length).length;
    strip.replaceChildren(...attempt.questions.map((q, i) => h("button", {
      type: "button", "aria-label": `Question ${i + 1}`,
      class: i === index ? "current" : answers.get(q.id).length ? "done" : "",
      onclick: () => go(i),
    }, i + 1)));
  }
  function field(q) {
    const value = answers.get(q.id);
    const disabled = over(q);
    if (q.type === "short_answer") {
      return h("label", {}, "Votre réponse", h("input", {
        type: "text", maxLength: 300, value: value[0] ?? "", autocomplete: "off", disabled,
        oninput: (e) => set(q.id, e.target.value.trim() ? [e.target.value] : []),
      }));
    }
    const multiple = q.type === "multiple_choice";
    const choices = q.type === "true_false" ? [{ id: true, text: "Vrai" }, { id: false, text: "Faux" }] : q.options;
    return h("div", {}, multiple && h("p", { class: "muted" }, "Plusieurs réponses possibles."),
      choices.map((o) => h("label", { class: "choice" }, h("input", {
        type: multiple ? "checkbox" : "radio", name: `q${q.id}`, checked: value.includes(o.id), disabled,
        onchange: (e) => {
          if (!multiple) return set(q.id, [o.id]);
          const now = answers.get(q.id).filter((v) => v !== o.id);
          set(q.id, e.target.checked ? [...now, o.id] : now);
        },
      }), o.text)));
  }
  const two = (n) => String(n).padStart(2, "0");
  const clock = (s) => (s >= 86400 ? `${Math.floor(s / 86400)} j ${Math.floor((s % 86400) / 3600)} h`
    : s >= 3600 ? `${Math.floor(s / 3600)} h ${two(Math.floor((s % 3600) / 60))}`
    : `${Math.floor(s / 60)}:${two(s % 60)}`);
  const globalEnd = attempt.remaining_seconds === null ? null : performance.now() + attempt.remaining_seconds * 1000;
  const globalLeft = () => (globalEnd === null ? null : Math.max(0, Math.ceil((globalEnd - performance.now()) / 1000)));
  function showTimer() {
    const g = globalLeft();
    total.textContent = g === null ? "" : `⏱ Test ${clock(g)}`;
    total.classList.toggle("low", g !== null && g <= 60);
    const s = left(attempt.questions[index]);
    timer.textContent = s === null ? "" : `Question ${clock(s)}`;
    timer.classList.toggle("low", s !== null && s <= 10);
  }
  function draw() {
    const q = attempt.questions[index];
    const last = index === attempt.questions.length - 1;
    box.replaceChildren(h("div", { class: "card" },
      h("p", { class: "muted" }, `Question ${index + 1} sur ${attempt.questions.length} · ${q.points} point(s)`),
      q.locked
        ? q.failed
          ? h("button", { onclick: () => { q.failed = false; draw(); } }, "Réessayer")
          : h("p", { class: "muted" }, "Chargement de la question…")
        : [h("p", { class: "statement" }, q.statement), field(q),
           over(q) && h("p", { class: "error" }, "Temps écoulé pour cette question.")]),
      h("div", { class: "actions between" },
        h("button", { class: "secondary", disabled: index === 0, onclick: () => go(index - 1) }, "Précédent"),
        h("button", { class: "secondary", disabled: last, onclick: () => go(index + 1) }, "Suivant"),
        h("button", { onclick: finish }, "Terminer et valider")));
    numbers();
    showTimer();
    if (q.locked && !q.failed) open(q);
  }

  // À zéro : on enregistre, on verrouille la question puis on passe à la suivante.
  let running = new Set(attempt.questions.filter((q) => ends.has(q.id) && !over(q)).map((q) => q.id));
  const interval = setInterval(() => {
    if (globalLeft() === 0) { showTimer(); finish(true); return; }
    const q = attempt.questions[index];
    if (ends.has(q.id) && !over(q)) running.add(q.id);
    for (const id of running) {
      const item = attempt.questions.find((x) => x.id === id);
      if (!over(item)) continue;
      running.delete(id);
      save();
      if (item === q) {
        draw();
        if (index < attempt.questions.length - 1) advance = setTimeout(() => go(index + 1), 1500);
      }
    }
    showTimer();
  }, 250);
  cleanup = () => { save(); clearInterval(interval); clearTimeout(advance); cleanup = () => {}; };

  view.append(h("div", { class: "actions between" }, h("h1", {}, attempt.title), h("div", { class: "actions" }, total, timer)), bar, strip, box, status);
  draw();
}

startApp("student", [["#/accueil", "Tableau de bord"], ["#/ecues", "Mes ECUE"], ["#/resultats", "Mes résultats"]],
  async ([page, id], view) => {
    cleanup();
    if (page === "ecues") view.append(h("h1", {}, "Mes ECUE"), ecueCards(await api("/ecues")));
    else if (page === "ecue") await ecuePage(view, id);
    else if (page === "resultats") view.append(h("h1", {}, "Mes résultats"), attemptRows(await api("/attempts")));
    else if (page === "tentative") {
      const attempt = await api(`/attempts/${id}`);
      if (attempt.status === "in_progress") player(view, attempt);
      else view.append(...[resultView(attempt)].flat(3).filter(Boolean));
    } else await home(view);
  });
