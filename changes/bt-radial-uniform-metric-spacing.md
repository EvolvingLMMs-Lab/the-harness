---
app: patch
---

Fix Behavior Tree radial ring spacing by normalizing angular demand by depth (`mu(v) = max(w(theta) / depth, sum(mu(c)))`) with anisotropic label clearance and a single uniform ring step (`r(d) = d * deltaR*`), eliminating disproportionate radial gaps across unbalanced branches while keeping all directional (`up`/`down`/`right`) layouts unchanged.
