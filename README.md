# Comelit Intercom pour Home Assistant

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/)
[![Validate](https://github.com/Dujonkev/home_assistant_comelit_intercom/actions/workflows/validate.yml/badge.svg)](https://github.com/Dujonkev/home_assistant_comelit_intercom/actions/workflows/validate.yml)

Intégration **non officielle** qui amène un visiophone **Comelit ViP** dans Home Assistant :
caméra de l'entrée, ouverture de la porte et enregistrement de clips, avec votre compte
de l'application Comelit.

> Fork maintenu par [@Dujonkev](https://github.com/Dujonkev) du travail de
> [jorgefspereira](https://github.com/jorgefspereira/home_assistant_comelit_intercom)
> (protocole issu de ses [Comelit command-line tools](https://github.com/jorgefspereira/comelit_tools)).
> Sans lien avec Comelit.

*English summary at the end of this page.*

## Nouveautés 0.3.3

- Action **`comelit_intercom.snapshot`** : photo qui attend le démarrage de la vidéo (jusqu'à 75 s),
  alors que `camera.snapshot` abandonne après 10 s, souvent avant la première image du moniteur.
- Reconnexion immédiate quand le moniteur coupe lui-même le flux vidéo (plus d'attente de 10 s).
- Une liste d'appareils vide renvoyée par le cloud ne fait plus disparaître les entités.

## Nouveautés 0.3.0

- **Sonnette** : une entité événement `event.…_sonnette` (`ring` / `call_ended`) déclenchée par
  la notification d'appel de l'app Comelit sur votre téléphone. Voir *Détection des appels*.
- Les diagnostics montrent la réponse brute du cloud (sources `DoorbellEventSource` comprises).

## Nouveautés 0.2.0

- **Interface en français** (configuration, entités, action d'enregistrement).
- Le bouton d'ouverture s'appelle maintenant **Ouvrir** (le nom forcé « Activate » empêchait la traduction).
- Nouvelle entité **Porte** (`lock`), désactivée par défaut : pratique pour Google Home, Alexa ou HomeKit.
- Nouveau capteur de diagnostic **Flux vidéo** par caméra : connecté ou non, résolution reçue, dernière erreur.
- **Diagnostics téléchargeables** (identifiants masqués) pour signaler un problème.
- Modèle d'appareil lisible (« ViP camera », « ViP door release »…) au lieu de « ViP endpoint » partout.
- Liens du manifeste vers ce dépôt, validation HACS + hassfest + tests automatiques sur GitHub.

### 0.1.3

- La dernière image valide reste affichée pendant qu'une connexion vidéo lente se rétablit.
- La connexion au moniteur reste ouverte 60 s pour que la vue suivante soit immédiate.
- Nouvel essai 10 s après un échec.
- Si le cloud Comelit est lent au démarrage, les appareils déjà connus sont réutilisés.

## Ce que fait l'intégration

| Besoin | Entité / action |
| --- | --- |
| Voir qui est à l'entrée | Caméra (images JPEG/MJPEG, environ 4 i/s) |
| Ouvrir la porte | Bouton **Ouvrir** pour chaque appareil `PowerController` |
| Ouvrir à la voix / HomeKit | Serrure **Porte** (à activer) |
| Savoir si la vidéo passe | Capteur binaire **Flux vidéo** (diagnostic) |
| Photo | Action `camera.snapshot` |
| Clip vidéo | Action `comelit_intercom.record` (MP4 sans son) |

La vidéo démarre à la demande, est partagée entre les vues et les enregistrements, et se
ferme 60 s après le dernier spectateur.

## Prérequis

- Home Assistant **2026.10 ou plus récent**.
- [HACS](https://www.hacs.xyz/).
- Un compte Comelit qui voit l'installation dans l'application officielle.

## Installation avec HACS

1. HACS → menu ⋮ → **Dépôts personnalisés**.
2. Ajoutez `https://github.com/Dujonkev/home_assistant_comelit_intercom`, type **Intégration**.
3. Cherchez **Comelit Intercom**, téléchargez-la, puis **redémarrez Home Assistant**.
4. **Paramètres → Appareils et services → Ajouter une intégration → Comelit Intercom**.
5. Connectez-vous avec l'e-mail et le mot de passe de l'application Comelit.

La configuration découvre les appareils sans ouvrir de porte ni lancer la vidéo.

> Vous veniez du dépôt de jorgefspereira ? Le domaine (`comelit_intercom`) et les
> identifiants uniques sont identiques : remplacez simplement le dépôt dans HACS,
> vos entités et automatisations sont conservées.

## Caméra

Les appareils classés `CAMERA` sont activés automatiquement. Les autres appareils avec vidéo
(platines, standards) sont créés désactivés : activez-les seulement si besoin.

```yaml
type: picture-entity
entity: camera.entree
camera_view: live
show_state: false
```

Un premier démarrage à froid peut prendre plusieurs dizaines de secondes ; la dernière bonne
image est montrée pendant ce temps. Après un échec, l'intégration attend 10 s avant de
réessayer et n'écrit qu'un avertissement par coupure.

**Configurer** permet de demander HD ou SD. Certains moniteurs envoient quand même du 320×240 :
l'attribut *Résolution reçue* du capteur **Flux vidéo** indique ce qui arrive vraiment.

## Porte et relais

Le bouton **Ouvrir** envoie une seule commande `value: true` ; c'est l'appareil qui gère la
durée d'ouverture. L'API confirme la réception de la commande, pas la position réelle de la
gâche, et une commande ratée n'est jamais renvoyée automatiquement.

```yaml
action: button.press
target:
  entity_id: button.porte_immeuble_ouvrir
```

La serrure **Porte** fait la même chose : `lock.open` ou `lock.unlock` ouvre, l'état passe à
« ouverte » 5 s puis revient à « verrouillée » (état supposé). Elle est désactivée par défaut
pour ne pas créer de doublon ; activez-la dans les entités de l'appareil.

## Photos et clips

Autorisez un dossier dans `configuration.yaml`, puis redémarrez :

```yaml
homeassistant:
  allowlist_external_dirs:
    - /media/comelit
```

```yaml
action: comelit_intercom.snapshot   # attend la vidéo, contrairement à camera.snapshot
target:
  entity_id: camera.entree
data:
  filename: /media/comelit/entree.jpg
```

```yaml
action: comelit_intercom.record
target:
  entity_id: camera.entree
data:
  filename: /media/comelit/entree.mp4
  duration: 20
```

Durée : 1 à 300 s, comptées à partir de la première image. Le fichier est écrit à part puis
vérifié avant de remplacer l'ancien. `camera.record` et `camera.play_stream` ne sont pas pris
en charge.

## Détection des appels

Le cloud Comelit déclare des sources de sonnette (`DoorbellEventSource`) mais n'envoie les appels
qu'à l'app officielle (notification push) et aux assistants vocaux : aucune adresse ne permet de
les lire. L'intégration s'appuie donc sur la notification d'appel reçue par votre téléphone :

1. Installez l'app Comelit (connectée au même compte) et l'app compagnon Home Assistant sur le
   téléphone, notifications Comelit activées.
2. Dans l'app compagnon : **Paramètres → Gérer les capteurs → Dernière notification** : activez-le
   et accordez l'**accès aux notifications** (Android uniquement). Activez aussi
   **Dernière notification supprimée** pour l'événement *Appel terminé*.
3. Intégration → **Configurer** → choisissez le capteur *Dernière notification* du téléphone.

À chaque appel, `event.interphone_comelit_sonnette` passe à `ring` avec les attributs `title`,
`text`, `phone` et `doorbell` (nom de la sonnette si le texte le mentionne). Exemple :

```yaml
triggers:
  - trigger: state
    entity_id: event.interphone_comelit_sonnette
conditions:
  - condition: state
    entity_id: event.interphone_comelit_sonnette
    attribute: event_type
    state: ring
actions:
  - action: notify.notify
    data:
      message: "On sonne à l'interphone !"
```

Le délai dépend de la notification Comelit (en général quelques secondes) et le téléphone doit être
allumé et connecté. Un appel manqué peut redéclencher `ring` : filtrez sur l'attribut `text` si
besoin. iPhone non pris en charge (pas de capteur de notifications).

## Limites

- **Dépend du cloud Comelit** pour la connexion, la signalisation et l'ouverture de porte.
- **Sonnette via le téléphone** : la détection d'appel passe par la notification Android de l'app
  Comelit (voir plus haut), pas directement par le cloud.
- Pas d'audio, d'interphonie, d'enregistrement continu ni de flux RTSP/HLS/WebRTC natif.
- Les nouveaux appareils du compte apparaissent après un rechargement de l'intégration.
- Le moniteur peut limiter les sessions simultanées : fermez l'app officielle si la caméra
  reste noire.

## Signaler un problème

Joignez les **diagnostics** (page de l'intégration → ⋮ → *Télécharger les diagnostics* ;
e-mail et mot de passe y sont masqués), votre modèle de moniteur et votre version de Home
Assistant dans les [Issues GitHub](https://github.com/Dujonkev/home_assistant_comelit_intercom/issues)
ou sur le [sujet du forum HACF](https://forum.hacf.fr/t/integration-comelit-intercom-votre-visiophone-comelit-vip-dans-home-assistant/86781).

## Dépendance aiortc

L'intégration épingle une archive officielle d'aiortc au commit
[`34b5fd3`](https://github.com/aiortc/aiortc/commit/34b5fd3409220e1aeb8b62f2c56a9ae2085ca8c8),
compatible avec PyAV 19 utilisé par Home Assistant ; `aiortc==1.15.0` publié exige encore
PyAV < 18. Ne pas remplacer cette URL avant qu'une version publiée compatible soit testée.

## Identifiants

Home Assistant stocke l'e-mail et le mot de passe dans sa configuration normale ; protégez-la
ainsi que vos sauvegardes. Les jetons restent en mémoire. Le mot de passe n'est envoyé qu'au
point de connexion officiel de Comelit ; jetons, réponses et SDP ne sont jamais journalisés.

---

## English summary

Unofficial Home Assistant integration for Comelit ViP intercoms through the Comelit cloud:
entrance camera (JPEG/MJPEG), door release button, optional lock entity (assumed state),
a diagnostic *Video stream* connectivity sensor, MP4 recording action and redacted
diagnostics. Install as a HACS custom repository
(`https://github.com/Dujonkev/home_assistant_comelit_intercom`, type Integration).
Ring events come from the Comelit app notification on an Android phone (companion app *Last notification* sensor). Audio and talkback are not supported. Fork of
[jorgefspereira/home_assistant_comelit_intercom](https://github.com/jorgefspereira/home_assistant_comelit_intercom).
