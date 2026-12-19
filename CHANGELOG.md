# Journal des versions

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
