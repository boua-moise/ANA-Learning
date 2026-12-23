# Format d'import des questions

Fichier UTF-8, 2 Mo et 1 000 questions au maximum. `ecue_code` et `lesson_code` doivent correspondre à la leçon choisie.

```json
{
  "ecue_code": "INF101",
  "lesson_code": "INF101-COURS-01",
  "title": "Introduction à l'algorithmique",
  "questions": [
    {"type": "single_choice", "statement": "…",
     "options": [{"id": "A", "text": "…"}, {"id": "B", "text": "…"}],
     "correct_answers": ["B"], "explanation": "…", "points": 1},
    {"type": "multiple_choice", "statement": "…",
     "options": [{"id": "A", "text": "…"}, {"id": "B", "text": "…"}, {"id": "C", "text": "…"}],
     "correct_answers": ["A", "C"]},
    {"type": "true_false", "statement": "…", "correct_answers": [true]},
    {"type": "short_answer", "statement": "…", "correct_answers": ["booléen", "bool"], "points": 2}
  ]
}
```

| Champ | Obligatoire | Règle |
|---|---|---|
| type | oui | `single_choice`, `multiple_choice`, `true_false`, `short_answer` |
| statement | oui | énoncé |
| options | QCM seulement | 2 à 10 propositions, `id` uniques |
| correct_answers | oui | identifiants (QCM), `true`/`false`, ou textes acceptés |
| explanation | non | affichée à la correction |
| points | non | 1 par défaut, de 0,01 à 100 |
| is_active | non | `true` par défaut |
| time_limit_seconds | non | chrono de la question, entier de 5 à 3600 ; absent = sans chrono |

- Une seule question invalide bloque tout le fichier : rien n'est enregistré.
- **Doublon** : même type et même énoncé (casse et accents ignorés). Il est ignoré et signalé.
- **Ajouter** complète la banque ; **Remplacer** supprime les questions de la leçon puis importe le fichier.
