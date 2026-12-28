# Comelit Intercom pour Home Assistant

[![Dernière version](https://img.shields.io/github/v/release/Dujonkev/home_assistant_comelit_intercom?label=version&color=0b5fa5)](https://github.com/Dujonkev/home_assistant_comelit_intercom/releases)
![Marketplace : ajout par lien](https://img.shields.io/badge/Marketplace-ajout%20par%20lien-41BDF5.svg)
[![Validate](https://github.com/Dujonkev/home_assistant_comelit_intercom/actions/workflows/validate.yml/badge.svg)](https://github.com/Dujonkev/home_assistant_comelit_intercom/actions/workflows/validate.yml)
[![Forum HACF](https://img.shields.io/badge/forum-HACF-18BCF2)](https://forum.hacf.fr/t/86781)
[![M'offrir un café](https://img.shields.io/badge/M'offrir%20un%20caf%C3%A9-FF813F?logo=buymeacoffee&logoColor=white)](https://buymeacoffee.com/mrdjango)

Intégration **non officielle** qui amène un visiophone **Comelit ViP** dans Home Assistant :
caméra de l'entrée, photo du dernier visiteur, ouverture de la porte, détection d'appel et
enregistrement de clips, avec votre compte de l'application Comelit.

> Fork maintenu par [@Dujonkev](https://github.com/Dujonkev) du travail de
> [jorgefspereira](https://github.com/jorgefspereira/home_assistant_comelit_intercom)
> (protocole issu de ses [Comelit command-line tools](https://github.com/jorgefspereira/comelit_tools)).
> Sans lien avec Comelit.

*English summary at the end of this page.*

Les nouveautés de chaque version sont dans le [journal des versions](CHANGELOG.md).

## Ce que fait l'intégration

| Besoin | Entité / action |
| --- | --- |
| Voir qui est à l'entrée | Caméra (images JPEG/MJPEG, environ 4 i/s) |
| Voir le dernier visiteur | Entité image **Dernier visiteur** (mise à jour sur photo ou sonnerie) |
| Ouvrir la porte | Bouton **Ouvrir** pour chaque appareil `PowerController` |
| Ouvrir à la voix / HomeKit | Serrure **Porte** (à activer) |
| Savoir si la vidéo passe | Capteur binaire **Flux vidéo** (diagnostic, mise à jour push) |
| Savoir qui a sonné et quand | Capteurs **Dernier appel** (20 derniers en attribut) et **Appels aujourd'hui** |
| Détecter les appels | Événement **Sonnette** (`ring` / `call_ended`) |
| Photo | Action `comelit_intercom.snapshot` (attend le démarrage de la vidéo) |
| Clip vidéo | Action `comelit_intercom.record` (MP4 avec audio si le moniteur en envoie) |
| Déclencher une sonnerie (iOS / webhook) | Action `comelit_intercom.trigger_ring` |
| Actualiser les appareils | Action `comelit_intercom.refresh_devices` |

La vidéo démarre à la demande, est partagée entre les vues et les enregistrements, et se
ferme 60 s après le dernier spectateur.

## Prérequis

- Home Assistant **2026.10 ou plus récent**.
- Un compte Comelit qui voit l'installation dans l'application officielle.

## Installation

1. **Paramètres → Marketplace → Ajouter grâce à un lien**.
2. Collez `https://github.com/Dujonkev/home_assistant_comelit_intercom`, puis **Ajouter**.
3. Installez **Comelit Intercom**, puis **redémarrez Home Assistant**.
4. **Paramètres → Appareils et services → Ajouter une intégration → Comelit Intercom**.
5. Connectez-vous avec l'e-mail et le mot de passe de l'application Comelit.

La configuration découvre les appareils sans ouvrir de porte ni lancer la vidéo. Vous pouvez
modifier vos identifiants à tout moment via **⋮ → Reconfigurer**.

> Vous veniez du dépôt de jorgefspereira ? Le domaine (`comelit_intercom`) et les
> identifiants uniques sont identiques : remplacez simplement le dépôt dans le Marketplace,
> vos entités et automatisations sont conservées.

## Carte dédiée (`custom:comelit-intercom-card`)

<p align="center"><img src="docs/carte.png" alt="Carte Comelit Intercom, thèmes clair et sombre" width="720"></p>

Photo du dernier visiteur, accès à la vidéo, ouverture des portes (**deux appuis** pour éviter les erreurs) et journal des derniers appels.

La carte est fournie et chargée automatiquement par l'intégration. Tableau de bord → **Modifier** → **+ Ajouter une carte** → cherche « Comelit Intercom », ou en YAML :

```yaml
type: custom:comelit-intercom-card
```

Elle retrouve les entités toute seule. Avec plusieurs appareils, choisis le bon dans l'éditeur de la carte.

## Caméra et dernier visiteur

Les appareils classés `CAMERA` sont activés automatiquement. Les autres appareils avec vidéo
(platines, standards) sont créés désactivés : activez-les seulement si besoin.

Chaque caméra expose également une entité image **Dernier visiteur** (`image.*_dernier_visiteur`)
qui conserve automatiquement la dernière photo prise via `comelit_intercom.snapshot`, et peut
optionnellement capturer automatiquement une photo à chaque sonnerie (option **Capturer
automatiquement la photo du dernier visiteur à la sonnerie** dans **Configurer**).

Un exemple complet de tableau de bord (flux en direct, dernier visiteur, état vidéo, dernier
appel et bouton d'ouverture avec confirmation) est disponible dans
[`examples/carte-interphone.yaml`](examples/carte-interphone.yaml).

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

## Photos, clips et actions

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
vérifié avant de remplacer l'ancien. L'audio est inclus automatiquement si le moniteur en
envoie sur la session WebRTC. `camera.record` et `camera.play_stream` ne sont pas pris en
charge.

### Actualiser les appareils sans redémarrer

```yaml
action: comelit_intercom.refresh_devices
```

Relance la découverte cloud, met à jour le cache des appareils et recharge l'intégration.

## Détection des appels

Le cloud Comelit déclare des sources de sonnette (`DoorbellEventSource`) mais n'envoie les appels
qu'à l'app officielle (notification push) et aux assistants vocaux : aucune adresse ne permet de
les lire. Deux méthodes sont prises en charge :

### 1. Via un téléphone Android (app compagnon Home Assistant)

1. Installez l'app Comelit (connectée au même compte) et l'app compagnon Home Assistant sur le
   téléphone, notifications Comelit activées.
2. Dans l'app compagnon : **Paramètres → Gérer les capteurs → Dernière notification** : activez-le
   et accordez l'**accès aux notifications** (Android uniquement). Activez aussi
   **Dernière notification supprimée** pour l'événement *Appel terminé*.
3. Intégration → **Configurer** → choisissez le capteur *Dernière notification* de chaque téléphone.

Les notifications de service et d'appel manqué sont filtrées automatiquement via l'option
**Mots-clés de notification ignorés** (par défaut : `service is running`, `appel manqué`,
`missed call`). Si plusieurs téléphones sont configurés, un anti-rebond de 30 s évite tout
doublon même si le premier téléphone a déjà fermé la notification.

### 2. Via Raccourcis iOS, Apple Watch ou webhook (`comelit_intercom.trigger_ring`)

```yaml
action: comelit_intercom.trigger_ring
data:
  title: "Interphone"
  text: "On sonne à l'entrée"
  source: "ios_shortcut"
```

Cette action déclenche directement l'entité événement `event.comelit_intercom_sonnette` (et la
capture automatique du **Dernier visiteur** si l'option est activée).

À chaque appel, `event.comelit_intercom_sonnette` passe à `ring` avec les attributs `title`,
`text`, `phone` et `doorbell` (nom de la sonnette si le texte le mentionne).

## Blueprints prêts à l'emploi

Deux blueprints d'automatisation sont fournis dans `blueprints/automation/comelit_intercom/` :

- **[`sonnette_notification.yaml`](blueprints/automation/comelit_intercom/sonnette_notification.yaml)** :
  à la sonnerie, capture une photo avec `comelit_intercom.snapshot`, envoie une notification
  mobile avec la photo du visiteur et un bouton d'action **Ouvrir la porte**.
- **[`enregistrement_sonnette.yaml`](blueprints/automation/comelit_intercom/enregistrement_sonnette.yaml)** :
  à la sonnerie, enregistre automatiquement un clip MP4 de 20 s (durée configurable).

## Limites

- **Dépend du cloud Comelit** pour la connexion, la signalisation et l'ouverture de porte.
- **Sonnette via le téléphone / déclencheur externe** : la détection d'appel passe par la
  notification Android de l'app Comelit ou par `comelit_intercom.trigger_ring`, pas directement
  par le cloud.
- Pas d'interphonie bidirectionnelle (talkback), d'enregistrement continu ni de flux
  RTSP/HLS/WebRTC natif.
- Le moniteur peut limiter les sessions simultanées : fermez l'app officielle si la caméra
  reste noire.

## Signaler un problème

Joignez les **diagnostics** (page de l'intégration → ⋮ → *Télécharger les diagnostics* ;
identifiants, capteurs de téléphone et identifiants cloud y sont masqués), votre modèle de
moniteur et votre version de Home Assistant dans les
[Issues GitHub](https://github.com/Dujonkev/home_assistant_comelit_intercom/issues)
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
entrance camera (JPEG/MJPEG), *Last visitor* image entity, door release button, optional lock
entity (assumed state), push-updated diagnostic *Video stream* connectivity sensor, MP4
recording action (with optional audio muxing), `trigger_ring` and `refresh_devices` actions,
reconfigure flow, blueprints, Lovelace card example, and redacted diagnostics. Install it from
**Settings → Marketplace → Add from a link**
(`https://github.com/Dujonkev/home_assistant_comelit_intercom`). Ring events come from the Comelit app notification on an Android phone (companion
app *Last notification* sensor, with configurable ignored keywords and multi-phone debounce) or
from external triggers via `comelit_intercom.trigger_ring`. Two-way talkback is not supported.
Fork of [jorgefspereira/home_assistant_comelit_intercom](https://github.com/jorgefspereira/home_assistant_comelit_intercom).
