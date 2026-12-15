# QR EVENT — Site MVP prêt à configurer

Plateforme web Flask / SQLite : événements, billets nominatifs, QR Codes, scanner, espace administrateur et suivi des commissions.

## Installation
Python 3.10+ :
```bash
python -m venv .venv
# Windows : .venv\Scripts\activate
# macOS/Linux : source .venv/bin/activate
pip install -r requirements.txt
```
Définir une clé forte :
```bash
# macOS/Linux
export QR_EVENT_SECRET="remplacer-par-une-cle-longue-et-aleatoire"
# PowerShell
$env:QR_EVENT_SECRET="remplacer-par-une-cle-longue-et-aleatoire"
python app.py
```
Ouvrir http://127.0.0.1:5000

## Comptes de démonstration
- Admin : admin@qrevent.demo / Demo1234!
- Organisateur : organisateur@qrevent.demo / Demo1234!
- Agent : agent@qrevent.demo / Demo1234!

Changer tous les mots de passe avant déploiement public.

## Configuration Mobile Money
L'administrateur peut configurer dans l'API les paramètres d'affichage de chaque opérateur :
`POST /api/admin/payment-settings`
```json
{
  "provider": "Airtel Money",
  "enabled": true,
  "ussd_code": "CODE OFFICIEL FOURNI AU MARCHAND",
  "merchant_name": "QR EVENT",
  "instructions": "Composez le code officiel, choisissez paiement marchand, vérifiez le bénéficiaire et confirmez dans le menu opérateur."
}
```
Remplacer le fournisseur par `Moov Money` pour l'autre opérateur. Les vrais codes USSD, numéros marchands et parcours doivent être fournis par Airtel/Moov dans le cadre d'un contrat marchand. Ne pas inventer de code USSD.

Le client peut déclarer une transaction via `POST /api/payment-report` avec `ticket_id`, `provider`, `payer_phone`, `transaction_ref`. La déclaration reste en attente. L'administrateur consulte `GET /api/admin/payment-reports` et peut traiter avec `POST /api/admin/verify-payment/<report_id>` et `{"decision":"approve"}` ou `{"decision":"reject"}`.

**Attention :** cette validation est une procédure manuelle de secours, pas une preuve automatique de paiement. L'administrateur doit vérifier la transaction dans le portail marchand officiel avant d'approuver. La production doit utiliser les API et webhooks officiels signés des opérateurs ou d'un agrégateur agréé. Ne jamais demander au client son PIN Mobile Money et ne jamais le stocker.

## Commission et reversements
Le système calcule 7 % de commission plateforme et 93 % dus à l'organisateur sur les ventes confirmées. Les montants dus sont suivis; aucun virement réel n'est exécuté par cette version. Le modèle d'encaissement pour compte de tiers et les reversements doivent être validés avec les opérateurs, la banque et un conseil local avant lancement.

## Avant production obligatoire
- Obtenir contrats et accès API marchands Airtel Money et Moov Money pour le Gabon.
- Intégrer initiation/confirmation de paiement avec webhooks signés et idempotence.
- Mettre en place les reversements réels, remboursements, rapprochements et journal comptable.
- Déployer en HTTPS, PostgreSQL, sauvegardes, CSRF, limitation de débit, audit de sécurité.
- Remplacer les comptes démo, ajouter réinitialisation sécurisée des mots de passe et permissions d'agents par événement.
- Ajouter pages publiques de vente, conditions générales, politique de confidentialité et assistance.
- Tester avec les environnements sandbox des opérateurs avant toute transaction réelle.

## Important
Le ZIP est un vrai code source installable et exécutable pour un MVP. Il ne constitue pas une connexion active aux réseaux Airtel/Moov : seul l'opérateur peut fournir les codes marchands et les identifiants/API nécessaires à l'encaissement réel.
