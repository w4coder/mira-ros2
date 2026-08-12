# Contribuer à Mira

Merci de contribuer à Mira. Les corrections ciblées et discutables en une pull
request sont plus faciles à relire que les refontes mêlant plusieurs sujets.

## Mise en route

```bash
git clone https://github.com/YOUR_GITHUB_ACCOUNT/mira.git
cd mira
./install.sh
mira doctor
```

Pour travailler uniquement sur l'interface :

```bash
npm --prefix ui-next ci
npm --prefix ui-next run dev
```

Le mode `mira demo` remplace le robot par des données fictives et permet de tester
l'interface sans micro, caméra, GPU ou modèle.

## Avant une pull request

```bash
mira check
npm --prefix ui-next run lint
npm --prefix ui-next run build
source /opt/ros/humble/setup.bash
source install/setup.bash
colcon test --event-handlers console_direct+
```

- N'ajoutez ni `.env`, ni mémoire utilisateur, ni enregistrement réel.
- Ajoutez un test pour une correction comportementale.
- Documentez les nouveaux paramètres et dépendances.
- Indiquez la provenance et la licence de tout asset.

Les contributions sont acceptées sous la licence Apache-2.0 du projet.
