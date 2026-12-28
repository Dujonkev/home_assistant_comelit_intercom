# Journal des versions

## 0.5.2

- **Dernière photo conservée** : l'image du dernier visiteur est maintenant sauvegardée sur disque (conservée après un redémarrage ou rechargement), mise à jour aussi lors d'une vue en direct ou d'une capture caméra, et rechargée sans cache périmé dans la carte Lovelace.

## 0.5.1

- **Reconfigurer** : l'intégration ne se recharge plus deux fois de suite après la modification.

## 0.5.0

- **Carte Lovelace dédiée `custom:comelit-intercom-card`**, chargée automatiquement : photo du dernier visiteur, vidéo en direct, ouverture des portes (deux appuis) et derniers appels.
- **Journal des appels** : capteurs « Dernier appel » (les 20 derniers en attribut) et « Appels aujourd'hui », gardés après un redémarrage.

## 0.4.0

- **Image « Dernier visiteur »** : la dernière photo prise quand on sonne, gardée après l'appel.
- **Nouvelles actions** : enregistrement d'un **clip MP4** depuis la caméra de la porte (avec le son quand le moniteur le fournit), **déclencher la sonnette** depuis un raccourci iOS, un webhook…, et **actualiser les appareils** sans redémarrer Home Assistant.
- **Reconfigurer le compte** (e-mail ou mot de passe) sans supprimer l'intégration.
- Vidéo plus fiable : capteur de flux vidéo poussé en direct, gestion du flux renforcée.
- Icônes pour toutes les entités, textes français et anglais complets, normes Home Assistant 2026.
- **Blueprints** « Notification de sonnette » et « Enregistrement à la sonnette », et carte d'exemple `examples/carte-interphone.yaml`.

## 0.3.5

- La notification permanente « Comelit Service is running » de l'app Comelit ne déclenche plus la sonnette.

## 0.3.4

- Dépendance `aiortc` écrite sans espace, comme l'exige la validation de Home Assistant.

## 0.3.3

- Action **`comelit_intercom.snapshot`** : photo qui attend le démarrage de la vidéo (jusqu'à 75 s), alors que `camera.snapshot` abandonne après 10 s, souvent avant la première image du moniteur.

## 0.3.2

- Reconnexion immédiate quand le moniteur coupe lui-même le flux vidéo (plus d'attente de 10 s).

## 0.3.1

- Une liste d'appareils vide renvoyée par le cloud ne fait plus disparaître les entités.

## 0.3.0

- **Sonnette** : une entité événement (`ring` / `call_ended`) déclenchée par la notification d'appel de l'app Comelit sur votre téléphone.

## 0.2.1

- Les diagnostics montrent la réponse brute du cloud (sources `DoorbellEventSource` comprises).

## 0.2.0

- **Interface en français** (configuration, entités, action d'enregistrement).
- Le bouton d'ouverture s'appelle maintenant **Ouvrir**.
- Nouvelle entité **Porte** (`lock`), désactivée par défaut : pratique pour Google Home, Alexa ou HomeKit.
- Nouveau capteur de diagnostic **Flux vidéo** par caméra.
- **Diagnostics téléchargeables** (identifiants masqués).
- Modèle d'appareil lisible au lieu de « ViP endpoint » partout.

## 0.1.3

- La dernière image valide reste affichée pendant qu'une connexion vidéo lente se rétablit.
- La connexion au moniteur reste ouverte 60 s pour que la vue suivante soit immédiate.
- Nouvel essai 10 s après un échec.
- Si le cloud Comelit est lent au démarrage, les appareils déjà connus sont réutilisés.
