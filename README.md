# agent-finance
Simulation de trading en argent **fictif**. Aucun courtier, aucun ordre réel, pas un conseil financier.

- Départ 200 €, défi 400 €, plancher 100 €.
- Risque maximal : 10 € par trade, 30 € par jour. Sans effet de levier, 2 positions maximum.
- VGK suit les actions européennes cotées en dollars (indice différent du MSCI Europe).
- ETF : cassure des 15 premières minutes, stop au milieu de la plage, objectif 2R, vente avant la clôture.
- Bitcoin : cassure du plus haut de 24 h, stop -1,5 %, objectif +3 %.
- Frais supposés : 0,1 % par ordre (ETF), 0,25 % (bitcoin), plus 0,05 % de glissement. Frais fixes non simulés.
- Cours Yahoo (non officiels). Les cours Euronext (CW8, IMAE) ont environ 15 min de retard : alertes seulement. Les achats simulés se font sur SPY, URTH, VGK et le bitcoin.
