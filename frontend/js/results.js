import { h, date } from "./core.js";

const show = (q, value) => {
  if (q.type === "true_false") return value ? "Vrai" : "Faux";
  return q.options.find((o) => o.id === value)?.text ?? value;
};

// Affichage d'une tentative terminée (étudiant et administrateur).
export function resultView(a) {
  const note = a.score_20;
  return [
    h("h1", {}, a.title),
    h("p", { class: "muted" }, `${a.ecue_code} · ${a.mode === "exam" ? "Examen" : "Entraînement"} · ${date(a.submitted_at)}`),
    h("div", { class: "card" },
      h("p", { class: "score" }, `${note?.toLocaleString("fr-FR")}/20`),
      h("p", {}, `${a.score} point(s) sur ${a.max_score} · ${a.correct_count} bonne(s) réponse(s) sur ${a.total_questions}`),
      note >= 16 && h("span", { class: "badge gold" }, "Très bon résultat"),
      a.status === "expired" && h("p", { class: "error" }, "Temps écoulé : seules les réponses enregistrées à temps ont été corrigées.")),
    a.show_correction
      ? [h("h2", {}, "Correction détaillée"), a.questions.map((q) => h("div", { class: `card correction ${q.is_correct ? "ok" : "ko"}` },
          h("span", { class: `badge ${q.is_correct ? "ok" : "ko"}` }, q.is_correct ? "Correct" : "Incorrect"),
          h("p", { class: "statement" }, `${q.position}. ${q.statement}`),
          h("p", {}, "Réponse donnée : ", q.answer ? q.answer.map((v) => show(q, v)).join(" ; ") : "aucune"),
          h("p", {}, h("strong", {}, q.type === "short_answer" ? "Réponses acceptées : " : "Bonne réponse : "),
            q.correct_answers.map((v) => show(q, v)).join(" ; ")),
          q.explanation && h("p", { class: "muted" }, q.explanation)))]
      : h("p", { class: "muted" }, "La correction détaillée n'est pas affichée pour cet examen."),
  ];
}
