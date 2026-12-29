"""Pages déjà lues d'un document déposé : texte du PDF et résultat de l'OCR, page par page.

C'est la lecture brute qui est conservée, pas son interprétation : une règle améliorée s'applique aussitôt aux documents
déjà lus, sans nouvel OCR. Une page illisible n'est pas enregistrée, elle sera donc retentée à la prochaine lecture. Ce module sert aux processus de lecture : il n'importe ni la base ni les modèles."""
from __future__ import annotations

import gzip
import json
import os

# À incrémenter quand la reconnaissance change (résolution, prétraitement, classement des lignes) : tout est alors relu
ENGINE = "ocr-2"
SUFFIX = ".pages"
MAX_AUDIT = 80                 # pages lues par la recherche du rapport du commissaire aux comptes ; les actes sont lus en entier
NATIVE_TEXT_MIN_CHARS = 80     # en dessous, la page est considérée comme une image et passe à l'OCR


class PageStore:
    def __init__(self, path: str | None = None):
        self.path = path
        self.total: int | None = None
        self.signature: bool | None = None   # signature électronique du PDF
        self.pages: dict[int, dict] = {}
        self.changed = False
        if path and os.path.exists(path):
            with open(path, "rb") as f:
                self._load(f.read())

    def _load(self, body: bytes) -> None:
        d = json.loads(gzip.decompress(body))
        if d.get("v") == ENGINE:
            self.total, self.signature = d["total"], d.get("signature")
            self.pages = {int(n): p for n, p in d["pages"].items()}

    def save(self) -> None:
        if not self.path or not self.changed:
            return
        body = json.dumps({"v": ENGINE, "total": self.total, "signature": self.signature, "pages": self.pages},
                          ensure_ascii=False, separators=(",", ":")).encode()
        with open(self.path + ".tmp", "wb") as f:
            f.write(gzip.compress(body, 6))
        os.replace(self.path + ".tmp", self.path)  # un arrêt brutal laisse la version précédente intacte
        self.changed = False

    # --- texte du PDF (numéros de page à partir de 1)
    def text(self, n: int) -> str | None:
        return self.pages.get(n, {}).get("t")

    def set_text(self, n: int, text: str) -> None:
        self.pages.setdefault(n, {})["t"] = text
        self.changed = True

    # --- OCR
    def ocr(self, n: int) -> tuple[list[dict], list[dict]] | None:
        p = self.pages.get(n, {})
        if "l" not in p:
            return None
        return ([{"block": b, "par": a, "conf": c, "statut": s, "words": [tuple(w) for w in words]} for b, a, c, s, words in p["l"]],
                p.get("z") or [])

    def set_ocr(self, n: int, lines: list[dict], zones: list[dict]) -> None:
        self.pages.setdefault(n, {}).update(
            l=[[ln["block"], ln["par"], ln["conf"], ln["statut"], ln["words"]] for ln in lines], z=zones)
        self.changed = True

    def complete(self, accounts: bool = False) -> bool:
        """Vrai si le PDF n'est plus nécessaire : toutes les pages que l'analyse utilise sont connues."""
        if self.total is None or (accounts and self.signature is None):
            return False
        return not any(self.to_read(n) for n in range(1, self.total + 1))

    def to_read(self, n: int) -> bool:
        """Vrai si le texte de la page est inconnu, ou si c'est une image qui n'a pas été reconnue."""
        t = self.text(n)
        return t is None or (len(t.strip()) < NATIVE_TEXT_MIN_CHARS and self.ocr(n) is None)
