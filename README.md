# ANA Learning 1.1

Plateforme universitaire d'entraînement et d'examens, **ANA Mentorat Informatique**.
FastAPI · PostgreSQL · HTML / CSS / JavaScript sans framework.

## Démarrage avec Docker (recommandé, Windows, macOS ou Linux)

1. Installez Docker Desktop (ou Docker Engine sous Linux) et lancez-le.
2. Copiez `.env.example` sous le nom `.env`, puis renseignez :
   - `SECRET_KEY` : au moins 32 caractères aléatoires ;
   - `POSTGRES_PASSWORD` : lettres et chiffres uniquement.
3. Dans un terminal ouvert dans ce dossier :

```
docker compose up -d --build
docker compose exec app python -m app.cli create-admin
docker compose exec app python -m app.cli seed-demo      # facultatif : données de démonstration
```

4. Ouvrez http://localhost:8000. L'administrateur et les étudiants utilisent la même page de connexion.

Arrêt : `docker compose down` (les données sont conservées ; `down -v` les efface).

## Installation sans Docker

Il faut Python 3.11 ou plus et PostgreSQL 14 ou plus. Créez la base :

```
CREATE USER ana WITH PASSWORD 'votre_mot_de_passe';
CREATE DATABASE ana_learning OWNER ana;
```

Puis, avec `.env` rempli (`SECRET_KEY` et `DATABASE_URL`) :

```
python -m venv .venv
.venv\Scripts\activate            # Linux / macOS : source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
python -m app.cli create-admin
uvicorn app.main:app
```

## Première utilisation

1. **Établissements** : créez l'université. Les étudiants la choisissent à l'inscription.
2. **ECUE**, puis **Leçons** (réglez tentatives, nombre de questions, mélange, explications).
3. **Import JSON** ou saisie des questions une par une.
4. **Examens** : choisissez le nombre de questions par leçon, puis cochez « Publié ».
5. **Résultats** : consultation, correction détaillée et export CSV.

## Règles de fonctionnement à connaître

- **Notation** : tout ou rien par question. Un QCM multiple n'est juste que si toutes les bonnes réponses, et elles seules, sont cochées.
- **Réponse courte** : casse, accents, espaces répétés et ponctuation finale sont ignorés. Listez les variantes acceptées.
- **Tentatives** : une tentative commencée compte. L'étudiant la reprend tant qu'elle n'est pas validée.
- **Période** : ouverture et fermeture facultatives sur chaque leçon et examen. Hors période, on ne peut pas commencer ; à la fermeture, les tests en cours sont validés avec les réponses enregistrées.
- **Chrono général** : facultatif, en minutes, réglé sur la leçon ou l'examen. À zéro, le test est validé avec les réponses enregistrées.
- **Chronomètre par question** : facultatif (5 à 3 600 s). Il démarre à l'affichage, continue si l'étudiant change de question, et est contrôlé par le serveur avec 3 secondes de tolérance.
- **Rôles** : l'administrateur principal gère tout. Un *super admin* gère ses établissements et y crée des admins. Un *admin* gère ses établissements. Chacun peut avoir plusieurs établissements et ne voit pas les autres.
- **Historique** : chaque tentative garde une copie des questions. Corriger une question ne modifie pas les notes passées.
- **Établissements** : un étudiant ne voit que les ECUE de son établissement et ses propres résultats.
- **Suppression** : un élément déjà utilisé ne se supprime pas, il se désactive.
- **Mot de passe oublié** : Étudiants → « Réinitialiser l'accès ».

Le format des fichiers d'import est décrit dans [docs/FORMAT_JSON.md](docs/FORMAT_JSON.md), avec des exemples dans `examples/`.

## Sauvegarde et restauration (installation Docker)

Linux, macOS ou Git Bash :

```
sh scripts/backup.sh
sh scripts/restore.sh backups/ana_AAAAMMJJ_HHMMSS.dump
```

PowerShell (n'utilisez pas `>`, qui peut abîmer le fichier) :

```
docker compose exec db pg_dump -U ana -Fc -f /tmp/ana.dump ana_learning
docker compose cp db:/tmp/ana.dump ./ana.dump
```

Conservez les sauvegardes hors du serveur.

## Mise en ligne

L'application n'écoute que sur la machine elle-même (`127.0.0.1:8000`). Pour l'ouvrir aux étudiants, placez Nginx devant (`deploy/nginx.conf`) et **activez HTTPS** : sans lui, les mots de passe circulent en clair.

Gardez un seul processus Uvicorn : le blocage après 5 échecs de connexion est tenu en mémoire.

## Tests

Les tests **effacent** leur base : utilisez une base dédiée dont le nom finit par `_test`.

```
pip install -r requirements-dev.txt
createdb -O ana ana_test
TEST_DATABASE_URL=postgresql+asyncpg://ana:MOT_DE_PASSE@localhost:5432/ana_test pytest
```

(PowerShell : `$env:TEST_DATABASE_URL="..."; pytest`)

## Limites de la version 1.0

- Pas de vérification de l'adresse e-mail ni de matricule : toute personne peut s'inscrire dans un établissement actif.
- Pas de limite sur le nombre d'inscriptions : ajoutez-en une (par exemple dans Nginx) avant une ouverture publique.
- Pas d'envoi d'e-mails.
- Le rôle (admin ou super admin) est le même pour tous les établissements d'un compte.
- Aucune surveillance anti-triche (changement d'onglet, etc.) : les examens sont des évaluations formatives.
- Les listes de l'administration affichent au plus 500 étudiants et 1 000 résultats (l'export CSV est complet).

Documentation interactive de l'API : http://localhost:8000/api/docs
