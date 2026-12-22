import { api, date, h, showError, startApp, table } from "./core.js";
import { resultView } from "./results.js";

let cleanup = () => {};

const attemptsText = (x) =>
  x.max_attempts ? `Tentatives : ${x.attempts_used}/${x.max_attempts}` : `Tentatives : ${x.attempts_used} (illimitées)`;

function startButton(view, path, x, label) {
  const exhausted = !x.in_progress && x.max_attempts && x.attempts_used >= x.max_attempts;
  return h("button", {
    disabled: exhausted || !x.question_count,
    onclick: async (event) => {
      const timed = x.duration_minutes && !x.in_progress;
      if (timed && !confirm(`Le chronomètre de ${x.duration_minutes} minutes démarre immédiatement. Commencer ?`)) return;
      event.target.disabled = true;
      try {
        const attempt = await api(path, { method: "POST" });
        location.hash = `#/tentative/${attempt.id}`;
      } catch (error) {
        event.target.disabled = false;
        showError(view, error);
      }
    },
  }, x.in_progress ? "Reprendre" : exhausted ? "Tentatives épuisées" : label);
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
      h("p", { class: "muted" }, `${x.question_count} question(s) · ${attemptsText(x)}`),
      h("div", { class: "actions" }, startButton(view, `/lessons/${x.id}/attempts`, x, "S'entraîner"))))),
    h("h2", {}, "Examens"),
    e.exams.length
      ? h("div", { class: "grid" }, e.exams.map((x) => h("div", { class: "card" },
          h("h3", {}, x.title), h("p", {}, x.description),
          h("p", { class: "muted" }, `${x.question_count} question(s) · ${x.duration_minutes ? `${x.duration_minutes} min` : "sans chronomètre"} · ${attemptsText(x)}`),
          h("div", { class: "actions" }, startButton(view, `/exams/${x.id}/attempts`, x, "Commencer l'examen")))))
      : h("p", { class: "card muted" }, "Aucun examen publié."));
}

function player(view, attempt) {
  const answers = new Map(attempt.questions.map((q) => [q.id, q.answer ?? []]));
  let index = 0;
  let closed = false;
  let pending = null;
  const dirty = new Set();
  const status = h("p", { class: "muted", role: "status" });
  const timer = h("span", { class: "timer" });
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
  async function finish(automatic) {
    if (closed) return;
    const empty = attempt.questions.filter((q) => !answers.get(q.id).length).length;
    if (!automatic && !confirm(`${empty ? `${empty} question(s) sans réponse. ` : ""}Valider définitivement ?`)) return;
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

  const bar = h("progress", { max: attempt.questions.length });
  const strip = h("div", { class: "numbers" });
  function numbers() {
    bar.value = attempt.questions.filter((q) => answers.get(q.id).length).length;
    strip.replaceChildren(...attempt.questions.map((q, i) => h("button", {
      type: "button", "aria-label": `Question ${i + 1}`,
      class: i === index ? "current" : answers.get(q.id).length ? "done" : "",
      onclick: () => { index = i; draw(); },
    }, i + 1)));
  }
  function field(q) {
    const value = answers.get(q.id);
    if (q.type === "short_answer") {
      return h("label", {}, "Votre réponse", h("input", {
        type: "text", maxLength: 300, value: value[0] ?? "", autocomplete: "off",
        oninput: (e) => set(q.id, e.target.value.trim() ? [e.target.value] : []),
      }));
    }
    const multiple = q.type === "multiple_choice";
    const choices = q.type === "true_false" ? [{ id: true, text: "Vrai" }, { id: false, text: "Faux" }] : q.options;
    return h("div", {}, multiple && h("p", { class: "muted" }, "Plusieurs réponses possibles."),
      choices.map((o) => h("label", { class: "choice" }, h("input", {
        type: multiple ? "checkbox" : "radio", name: `q${q.id}`, checked: value.includes(o.id),
        onchange: (e) => {
          if (!multiple) return set(q.id, [o.id]);
          const now = answers.get(q.id).filter((v) => v !== o.id);
          set(q.id, e.target.checked ? [...now, o.id] : now);
        },
      }), o.text)));
  }
  function draw() {
    const q = attempt.questions[index];
    const last = index === attempt.questions.length - 1;
    box.replaceChildren(h("div", { class: "card" },
      h("p", { class: "muted" }, `Question ${index + 1} sur ${attempt.questions.length} · ${q.points} point(s)`),
      h("p", { class: "statement" }, q.statement), field(q)),
      h("div", { class: "actions between" },
        h("button", { class: "secondary", disabled: index === 0, onclick: () => { index--; draw(); } }, "Précédent"),
        h("button", { class: "secondary", disabled: last, onclick: () => { index++; draw(); } }, "Suivant"),
        h("button", { onclick: () => finish(false) }, "Terminer et valider")));
    numbers();
  }

  let interval = null;
  if (attempt.remaining_seconds !== null) {
    // Compte à rebours calculé à partir du serveur, qui reste seul juge de l'échéance.
    const end = performance.now() + attempt.remaining_seconds * 1000;
    const tick = () => {
      const left = Math.max(0, Math.ceil((end - performance.now()) / 1000));
      timer.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
      timer.classList.toggle("low", left <= 60);
      if (left === 0) { clearInterval(interval); finish(true); }
    };
    interval = setInterval(tick, 500);
    tick();
  }
  cleanup = () => { save(); clearInterval(interval); cleanup = () => {}; };

  view.append(h("div", { class: "actions between" }, h("h1", {}, attempt.title), timer), bar, strip, box, status);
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
