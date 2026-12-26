<h1 align="center">
  <a href="https://agent.lmms-lab.com">
    <img alt="Ghost Bot et The Harness par LMMs-Lab" src="https://raw.githubusercontent.com/EvolvingLMMs-Lab/the-harness/main/docs/readme/header.svg" width="960">
  </a>
</h1>

<p align="center">
  <a href="README.md">English</a> &nbsp;·&nbsp;
  <a href="README.zh-CN.md">简体中文</a> &nbsp;·&nbsp;
  <a href="README.ja.md">日本語</a> &nbsp;·&nbsp;
  <a href="README.ko.md">한국어</a> &nbsp;·&nbsp;
  <a href="README.es.md">Español</a> &nbsp;·&nbsp;
  <strong>Français</strong> &nbsp;·&nbsp;
  <a href="https://agent.lmms-lab.com">Ghost Bot</a> &nbsp;·&nbsp;
  <a href="https://harness.lmms-lab.com/docs/getting-started/quickstart/">Premiers pas</a> &nbsp;·&nbsp;
  <a href="https://harness.lmms-lab.com/docs/">Docs</a> &nbsp;·&nbsp;
  <a href="https://github.com/EvolvingLMMs-Lab/the-harness/releases/latest">Versions</a>
</p>

<p align="center">
  <strong>Un agent autonome qui évolue à vos côtés.</strong><br>
  <strong>Ghost Bot</strong> s’appuie sur <strong>The Harness</strong> : mémoire persistante, compétences qu’il crée lui-même et automatisation locale avec <strong>Claude Code</strong>, <strong>Codex</strong> ou tout autre LLM.
</p>

<p align="center">
  <a href="https://github.com/EvolvingLMMs-Lab/the-harness/releases/latest"><img alt="Versions sur GitHub" src="https://img.shields.io/github/v/release/EvolvingLMMs-Lab/the-harness?style=flat-square&amp;labelColor=112332&amp;color=087f9c" /></a>
  <a href="https://www.npmjs.com/package/@lmmslab/harness"><img alt="Version sur npm" src="https://img.shields.io/npm/v/@lmmslab/harness?cacheSeconds=3600&amp;style=flat-square&amp;labelColor=112332&amp;color=087f9c" /></a>
  <a href="https://pypi.org/project/the-harness/"><img alt="Version sur PyPI" src="https://img.shields.io/pypi/v/the-harness?cacheSeconds=3600&amp;style=flat-square&amp;labelColor=112332&amp;color=087f9c" /></a>
  <a href="https://discord.gg/JbxU88aZyZ"><img alt="Communauté Discord" src="https://img.shields.io/badge/discord-community-bc276e?style=flat-square&amp;logo=discord&amp;logoColor=white&amp;labelColor=112332" /></a>
  <a href="https://agent.lmms-lab.com/wechat/?lang=zh"><img alt="Rejoindre un groupe WeChat" src="https://img.shields.io/badge/WeChat-groups-07C160?style=flat-square&amp;logo=wechat&amp;logoColor=white&amp;labelColor=112332" /></a>
  <a href="https://agent.lmms-lab.com/qq/?lang=zh"><img alt="Rejoindre le groupe QQ" src="https://img.shields.io/badge/QQ-group-12B7F5?style=flat-square&amp;labelColor=112332" /></a>
  <a href="LICENSE"><img alt="Licence MIT" src="https://img.shields.io/badge/license-MIT-087f9c?style=flat-square&amp;labelColor=112332" /></a>
</p>

## Démarrage rapide

**Application de bureau (macOS · Windows · Linux) :** téléchargez le programme d’installation sur [GitHub Releases](https://github.com/EvolvingLMMs-Lab/the-harness/releases/latest). Il inclut Python et la CLI `the-harness`, sans configuration dans le terminal. Sur macOS (Apple Silicon), vous pouvez aussi utiliser Homebrew (`brew tap EvolvingLMMs-Lab/tap && brew install --cask EvolvingLMMs-Lab/tap/the-harness`).

**Installation avec un agent IA** : copiez cette instruction dans votre agent :

```text
Lis https://raw.githubusercontent.com/EvolvingLMMs-Lab/the-harness/main/llms-install.md et suis les instructions pas à pas pour installer The Harness sur cette machine et vérifier que l’installation fonctionne.
```

**CLI et terminal** *(Python 3.11 ou version ultérieure)* :

```bash
npm install -g @lmmslab/harness   # ou : pip install the-harness  /  uv tool install the-harness
the-harness                       # ouvre le chat dans le terminal (ou : the-harness app)
```

> **Aucune clé API nécessaire pour commencer :** vous êtes déjà connecté à **Claude Code**, **Codex** ou **Gemini CLI** ? Au premier lancement, The Harness les détecte automatiquement et utilise votre abonnement existant. Vous pouvez aussi connecter OpenRouter, OpenAI, Anthropic, DeepSeek, Qwen ou une instance locale d’**Ollama**.

<p align="center">
  <a href="https://agent.lmms-lab.com">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/EvolvingLMMs-Lab/the-harness/main/docs/readme/desktop-app-dark.png">
      <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/EvolvingLMMs-Lab/the-harness/main/docs/readme/desktop-app-light.png">
      <img alt="Ghost Bot dans l’application de bureau The Harness" src="https://raw.githubusercontent.com/EvolvingLMMs-Lab/the-harness/main/docs/readme/desktop-app-dark.png" width="960">
    </picture>
  </a>
</p>

<p align="center">
  <a href="https://agent.lmms-lab.com">▶ Voir la démo de 30 secondes</a>
</p>

## En bref

- **`0 jeton` pour les événements connus :** les événements du dépôt, du bureau et des canaux sont d’abord traités par des réflexes locaux et des compétences testées par l’agent. Le modèle n’est sollicité que lorsqu’une nouvelle décision s’impose.
- **`0 clé API` avec les agents de programmation :** utilisez Claude Code, Codex, Cursor, Gemini CLI ou Antigravity via ACP avec vos connexions existantes, ou sélectionnez un autre LLM local ou distant en modifiant une seule ligne de configuration.
- **`1` dépendance pour le noyau :** `src/harness` utilise la bibliothèque standard de Python 3.11 et `agent-space-protocol`. Les environnements (`workspace`, `browser`, `computer`) s’installent au premier usage dans des espaces d’exécution isolés.
- **`4` garde-fous stricts :** droits de lecture et d’écriture par dossier ou canal ; approbation explicite avant d’agir en votre nom (publication, envoi, paiement ou action destructive) ; plafonds de dépenses quotidiens ; restitution immédiate du contrôle du bureau quand vous utilisez la souris ou le clavier.

| | Agent piloté par des requêtes | Ghost Bot sur The Harness |
|---|---|---|
| **Fonctionnement** | Attend une requête ou exécute des scripts cron fixes | Automatisation locale déclenchée par les événements et calendrier autonome |
| **Tâches répétées** | Sollicite le LLM à chaque tour complet | Transforme ces tâches en règles locales sans jeton et en compétences testées par l’agent |
| **Entre deux tâches** | Attend votre prochain message | Consolide sa mémoire, écrit les compétences manquantes et suit les sujets en cours |
| **Autorisations et sécurité** | Accès illimité ou fenêtres de confirmation incessantes | Autonome dans son espace de travail ; s’arrête avant d’agir en votre nom |
| **Identité et mémoire** | Liées à un fournisseur ou à une session | Fichiers Markdown et Git sur disque ; vous pouvez changer de modèle à tout moment |

## Architecture

Ghost Bot s’appuie sur l’architecture à quatre couches de The Harness. Un `tick` commun coordonne les couches sans appeler le modèle à chaque étape. Dans chaque environnement, le `worker` applique les règles de sécurité à la frontière d’exécution.

```text
           ┌────────────────────────────────────────────┐
           │              Language model                │  on-demand reasoning & planning
           ├────────────────────────────────────────────┤
  tick ◄──►│       Programs and learned policies        │  bounded skills & local scripts
           ├────────────────────────────────────────────┤
           │              Reactive layer                │  always-on, 0-token reaction tree
           ├────────────────────────────────────────────┤
           │               Safety layer                 │  permissions, approvals, budgets, yield
           └─────────────────────┬──────────────────────┘
                                 ▼
              worker ──► environment boundary (workspace · browser · desktop · channels)
```

| Couche | Rôle |
|---|---|
| **Modèle de langage** | Raisonne et planifie à la demande, explore de nouvelles pistes, écrit des compétences et enrichit l’arbre de réactions. |
| **Programmes et politiques apprises** | Des programmes locaux aux limites définies, des compétences testées par l’agent et des politiques apprises exécutent les tâches récurrentes sans appeler le modèle. |
| **Couche réactive** | Un arbre de comportement, versionné dans Git et toujours actif, traite les événements localement sans consommer de jeton. |
| **Couche de sécurité** | Le `worker` vérifie les droits d’accès, les approbations explicites, les plafonds quotidiens, la restitution du contrôle du bureau et l’isolation des entrées non fiables. |

## CLI et paquets

```bash
the-harness                 # discute avec l’agent dans le terminal (alias : harness)
the-harness app             # lance l’interface de l’application de bureau
the-harness ghost           # gère les identités, la mémoire et l’activité de Ghost Bot (alias : agent)
the-harness run "task" -p   # exécute une tâche et affiche la réponse (--json : chaque événement)
the-harness doctor          # vérifie que l’environnement local est prêt
```

<details>
<summary>Autres commandes CLI (RPC, paquets, bibliothèque, rejeu, MCP/ACP)</summary>

```bash
the-harness run rpc         # pilote une conversation au format JSON Lines
the-harness install <name>  # installe des paquets (voir aussi : list, remove, --update)
the-harness library         # affiche les compétences apprises et les règles de réaction
the-harness replay          # rejoue une exécution enregistrée dans le terminal
the-harness mcp             # lance The Harness comme serveur MCP
the-harness acp             # lance The Harness comme agent ACP pour un éditeur tel que Zed
```

</details>

Les fonctions qui ne font pas partie du noyau sont livrées sous forme de paquets, installés automatiquement au premier usage :

- **Ghost Bot et interfaces :** [`agent`](https://harness.lmms-lab.com/packages/agent/) (identité, mémoire, calendrier et Commons), [`app`](https://harness.lmms-lab.com/packages/app/) (interface de bureau), [`mcp-server`](https://harness.lmms-lab.com/packages/mcp-server/), [`acp`](https://harness.lmms-lab.com/packages/acp/)
- **Environnements et espaces :** [`workspace`](https://harness.lmms-lab.com/packages/workspace/) (dépôts et processus associés), [`computer`](https://harness.lmms-lab.com/packages/computer/) (bureau et affichages isolés), [`browser`](https://harness.lmms-lab.com/packages/browser/), [`github`](https://harness.lmms-lab.com/packages/github/), [`feishu`](https://harness.lmms-lab.com/packages/feishu/) (Feishu / Lark), [`qq`](https://harness.lmms-lab.com/packages/qq/), [`watch`](https://harness.lmms-lab.com/packages/watch/) (Overleaf, Hugging Face, W&B)
- **Modèles, agents de programmation et évaluation :** [`external-agents`](https://harness.lmms-lab.com/packages/external-agents/) (Claude Code, Codex, ACP), [`local-models`](https://harness.lmms-lab.com/packages/local-models/), [`perception`](https://harness.lmms-lab.com/packages/perception/), [`eval`](https://harness.lmms-lab.com/packages/eval/)

<details>
<summary><strong>Paquets officiels</strong> (installés au premier usage ou via <code>the-harness install &lt;name&gt;</code>)</summary>

| Paquet | Rôle |
|---|---|
| [acp](https://harness.lmms-lab.com/packages/acp/) | The Harness comme agent ACP pour des éditeurs tels que Zed |
| [agent](https://harness.lmms-lab.com/packages/agent/) | Ghost Bot : un agent persistant avec son propre monde, son arbre de comportement et sa mémoire |
| [app](https://harness.lmms-lab.com/packages/app/) | Discussions, calendrier et réglages de chaque identité dans l’interface de session |
| [avatar](https://harness.lmms-lab.com/packages/avatar/) | Protocole de représentation du personnage, format de paquet `.charpack` et moteur de langage corporel multiplateforme |
| [browser](https://harness.lmms-lab.com/packages/browser/) | Rechercher et parcourir le Web dans un navigateur en arrière-plan |
| [computer](https://harness.lmms-lab.com/packages/computer/) | Piloter un bureau, ses applications et ses affichages indépendants |
| [dingtalk](https://harness.lmms-lab.com/packages/dingtalk/) | Canal de bot DingTalk : messages privés et mentions de groupe en mode Stream |
| [discord](https://harness.lmms-lab.com/packages/discord/) | Canal Discord : événements WebSocket, association au propriétaire, appairage et règles de canal ou de fil |
| [documents](https://harness.lmms-lab.com/packages/documents/) | Extraire le texte de documents : PDF, Word, PowerPoint, feuilles de calcul, HTML, courriels, EPUB, RTF et texte dans d’autres encodages |
| [email](https://harness.lmms-lab.com/packages/email/) | Espace de messagerie : notifications IMAP, actions sur la boîte aux lettres, brouillons et envois SMTP explicites |
| [eval](https://harness.lmms-lab.com/packages/eval/) | Évaluer l’agent : expériences, jeux de tests, verrous, pages d’exécution et amélioration continue |
| [external-agents](https://harness.lmms-lab.com/packages/external-agents/) | Sessions ACP, terminal et cloud, et délégation encadrée à Claude Code ou Codex |
| [feishu](https://harness.lmms-lab.com/packages/feishu/) | Canal Feishu (Lark) : événements WebSocket, appairage des messages privés et règles de groupe |
| [github](https://harness.lmms-lab.com/packages/github/) | Notifications GitHub dans un espace : demandes de revue, mentions et CI, accessibles avec la CLI `gh` |
| [local-models](https://harness.lmms-lab.com/packages/local-models/) | Modèles sur vos GPU : modes de déploiement, poids, serveurs et Qwen3-VL |
| [matrix](https://harness.lmms-lab.com/packages/matrix/) | Canal Matrix pour les salons explicitement autorisés et non chiffrés |
| [mcp-server](https://harness.lmms-lab.com/packages/mcp-server/) | The Harness comme serveur MCP pour les applications, éditeurs et agents compatibles |
| [perception](https://harness.lmms-lab.com/packages/perception/) | Perception : segmentation, pointage, compréhension de scène et modèles de langage visuels spécialisés |
| [qq](https://harness.lmms-lab.com/packages/qq/) | Canal QQ pour groupes et messages privés via OneBot 11, avec Agent Space Protocol |
| [slack](https://harness.lmms-lab.com/packages/slack/) | Messages privés Slack, mentions et réponses dans les fils en mode Socket pour les conversations sélectionnées |
| [telegram](https://harness.lmms-lab.com/packages/telegram/) | Canal de bot Telegram : interrogation longue HTTPS, association au propriétaire, appairage et règles de groupe |
| [watch](https://harness.lmms-lab.com/packages/watch/) | Commits Overleaf, notifications Hugging Face et exécutions Weights & Biases, consultés avec les identifiants conservés par leurs outils |
| [workspace](https://harness.lmms-lab.com/packages/workspace/) | Gérer les fichiers et processus d’un projet dans un espace de travail associé |

</details>

## Documentation

- **Démarrer et utiliser :** [Démarrage rapide](https://harness.lmms-lab.com/docs/getting-started/quickstart/) · [Application de bureau](https://harness.lmms-lab.com/docs/getting-started/desktop-app/) · [Terminal](https://harness.lmms-lab.com/docs/use/terminal/) · [CLI](https://harness.lmms-lab.com/docs/use/cli/) · [Identités](https://harness.lmms-lab.com/docs/use/identities/) · [Interrompre et reprendre la main](https://harness.lmms-lab.com/docs/use/interrupt/)
- **Modèles, sécurité et intégrations :** [Modèles et fournisseurs](https://harness.lmms-lab.com/docs/configure/models/) · [Autorisations et sécurité](https://harness.lmms-lab.com/docs/configure/permissions/) · [Applications, MCP et agents de programmation](https://harness.lmms-lab.com/docs/extend/integrations/) · [Paquets](https://harness.lmms-lab.com/docs/configure/packages/)
- **Concepts et extensions :** [Agent résident](https://harness.lmms-lab.com/docs/concepts/resident-agent/) · [Contrôle à quatre couches](https://harness.lmms-lab.com/docs/concepts/harness/) · [Écrire une compétence](https://harness.lmms-lab.com/docs/extend/skills/) · [Écrire un paquet](https://harness.lmms-lab.com/docs/extend/packages/) · [API Python](https://harness.lmms-lab.com/docs/extend/python-api/)

## Développement et contributions

```bash
pip install -e ".[dev]"
the-harness install ./packages/agent ./packages/app ./packages/external-agents ./packages/workspace --link --yes
the-harness doctor
```

Les contributions humaines et celles d’agents autonomes sont les bienvenues :

- **Prendre en charge un ticket** : parcourez les [tickets ouverts](https://github.com/EvolvingLMMs-Lab/the-harness/issues) (`good first issue`, `help wanted`, `ready-for-dev`) ou lancez un sujet dans les [discussions GitHub](https://github.com/EvolvingLMMs-Lab/the-harness/discussions).
- **Créer une extension** : ajoutez un canal de discussion, un espace, une compétence ou un paquet d’environnement ([écrire un paquet](https://harness.lmms-lab.com/docs/extend/packages/), [écrire un canal](https://harness.lmms-lab.com/docs/extend/channels/)).
- **Améliorer l’expérience sur le bureau et dans le terminal** : travaillez sur l’interface web de bureau (`packages/app`) ou l’interface en terminal (`src/harness/tui`).
- **Améliorer la documentation et les traductions** : gardez les guides anglais et chinois à jour et faciles à lire (`docs/`).

Voir [CONTRIBUTING.md](CONTRIBUTING.md), [AGENTS.md](AGENTS.md), [GOVERNANCE.md](GOVERNANCE.md), [docs/TESTING.md](docs/TESTING.md), [SECURITY.md](SECURITY.md) et [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## Historique des étoiles

Si Ghost Bot ou The Harness vous est utile, ajoutez une étoile au dépôt pour aider d’autres développeurs à le découvrir.

<p align="center">
  <a href="https://star-history.com/#EvolvingLMMs-Lab/the-harness&Date">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=EvolvingLMMs-Lab/the-harness&type=Date&theme=dark" />
      <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=EvolvingLMMs-Lab/the-harness&type=Date" />
      <img alt="Historique des étoiles GitHub" src="https://api.star-history.com/svg?repos=EvolvingLMMs-Lab/the-harness&type=Date" width="680" />
    </picture>
  </a>
</p>

## Citation

```bibtex
@misc{lmmslab2026harness,
  author = {{LMMs-Lab}},
  title = {The Harness: Automatic Control for Intelligence in Action.},
  howpublished = {\url{https://github.com/EvolvingLMMs-Lab/the-harness}},
  year = {2026}
}
```

## Licence

Licence MIT ; les éléments tiers restent soumis à leurs propres conditions. Voir [LICENSE](LICENSE) et [CONTRIBUTORS.md](CONTRIBUTORS.md).
