"""Jauge circulaire du thermostat : arc de 270°, température actuelle, repère de consigne.

Les couleurs viennent de la feuille de style (qproperty-*), pour suivre le thème jour/nuit :
    .ha-menu .jauge { qproperty-couleurPiste: ...; qproperty-couleurArc: ...; ... }
"""

from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRectF, Qt, pyqtProperty
from PyQt6.QtGui import QColor, QConicalGradient, QFont, QPainter, QPen
from PyQt6.QtWidgets import QWidget

_DEBUT = 225.0  # angle de départ (bas gauche), sens horaire
_ETENDUE = 270.0


def _fmt(v: float | None, dec: int = 1) -> str:
    if v is None:
        return "--"
    t = f"{v:.{dec}f}".replace(".", ",")
    return t[:-2] if t.endswith(",0") else t


class JaugeThermostat(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setProperty("class", "jauge")
        self.setMinimumSize(200, 200)
        self._mini, self._maxi = 10.0, 28.0
        self._actuelle: float | None = None
        self._consigne: float | None = None
        self._etat = ""
        self._affichee = 0.0  # valeur animée de l'arc
        self._piste = QColor(255, 255, 255, 22)
        self._arc = QColor("#9680ff")
        self._arc_fin = QColor("#c9bfff")
        self._chauffe = QColor("#ffb36b")
        self._texte = QColor("#ffffff")
        self._discret = QColor(238, 240, 247, 140)
        self._anim = QPropertyAnimation(self, b"affichee", self)
        self._anim.setDuration(600)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    # ----- propriétés pilotées par le CSS -----
    def _gp(self) -> QColor:
        return self._piste

    def _sp(self, c: QColor) -> None:
        self._piste = c

    couleurPiste = pyqtProperty(QColor, _gp, _sp)

    def _ga(self) -> QColor:
        return self._arc

    def _sa(self, c: QColor) -> None:
        self._arc = c

    couleurArc = pyqtProperty(QColor, _ga, _sa)

    def _gaf(self) -> QColor:
        return self._arc_fin

    def _saf(self, c: QColor) -> None:
        self._arc_fin = c

    couleurArcFin = pyqtProperty(QColor, _gaf, _saf)

    def _gc(self) -> QColor:
        return self._chauffe

    def _sc(self, c: QColor) -> None:
        self._chauffe = c

    couleurChauffe = pyqtProperty(QColor, _gc, _sc)

    def _gt(self) -> QColor:
        return self._texte

    def _st(self, c: QColor) -> None:
        self._texte = c

    couleurTexte = pyqtProperty(QColor, _gt, _st)

    def _gd(self) -> QColor:
        return self._discret

    def _sd(self, c: QColor) -> None:
        self._discret = c

    couleurDiscrete = pyqtProperty(QColor, _gd, _sd)

    def _gaff(self) -> float:
        return self._affichee

    def _saff(self, v: float) -> None:
        self._affichee = v
        self.update()

    affichee = pyqtProperty(float, _gaff, _saff)

    # ----- données -----
    def definir(
        self, actuelle: float | None, consigne: float | None, etat: str, mini: float = 10, maxi: float = 28
    ) -> None:
        self._mini, self._maxi = float(mini), float(maxi)
        self._consigne = consigne
        self._etat = etat
        if self._actuelle is None and actuelle is not None:
            # première valeur : affichée directement (la fenêtre est reconstruite à chaque relevé)
            self._actuelle = actuelle
            self._affichee = actuelle
        elif actuelle != self._actuelle:
            depart = self._affichee if self._actuelle is not None else self._mini
            self._actuelle = actuelle
            self._anim.stop()
            self._anim.setStartValue(depart)
            self._anim.setEndValue(actuelle if actuelle is not None else self._mini)
            self._anim.start()
        self.update()

    def _angle(self, v: float) -> float:
        f = (min(max(v, self._mini), self._maxi) - self._mini) / max(0.1, self._maxi - self._mini)
        return _DEBUT - f * _ETENDUE  # Qt : degrés trigonométriques

    def paintEvent(self, a0) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cote = min(self.width(), self.height()) - 16
        epaisseur = max(8.0, cote * 0.065)
        r = QRectF((self.width() - cote) / 2, (self.height() - cote) / 2, cote, cote)
        centre = r.center()

        # piste
        stylo = QPen(self._piste, epaisseur, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(stylo)
        p.drawArc(r, int(_DEBUT * 16), int(-_ETENDUE * 16))

        # arc de la température actuelle
        if self._actuelle is not None:
            fin = self._angle(self._affichee)
            chauffe = self._etat in ("heating", "preheating")
            grad = QConicalGradient(centre, _DEBUT)
            debut_c = self._chauffe if chauffe else self._arc
            grad.setColorAt(0.0, debut_c)
            grad.setColorAt(0.75, self._chauffe.lighter(115) if chauffe else self._arc_fin)
            stylo = QPen(debut_c, epaisseur, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            stylo.setBrush(grad)
            p.setPen(stylo)
            p.drawArc(r, int(_DEBUT * 16), int((fin - _DEBUT) * 16))

        # repère de consigne : pastille sur la piste
        if self._consigne is not None:
            import math

            a = math.radians(self._angle(self._consigne))
            rayon = cote / 2
            pt = QPointF(centre.x() + rayon * math.cos(a), centre.y() - rayon * math.sin(a))
            p.setPen(QPen(QColor(12, 13, 20), 3))
            p.setBrush(self._texte)
            p.drawEllipse(pt, epaisseur * 0.62, epaisseur * 0.62)

        # textes au centre
        p.setPen(self._texte)
        f = QFont("Segoe UI Variable Display")
        f.setPixelSize(int(cote * 0.24))
        f.setWeight(QFont.Weight.Light)
        p.setFont(f)
        haut = QRectF(r.left(), centre.y() - cote * 0.2, cote, cote * 0.28)
        p.drawText(haut, Qt.AlignmentFlag.AlignCenter, f"{_fmt(self._actuelle)}°")

        p.setPen(self._discret)
        f2 = QFont("Segoe UI Variable Text")
        f2.setPixelSize(max(11, int(cote * 0.065)))
        f2.setWeight(QFont.Weight.DemiBold)
        p.setFont(f2)
        bas = QRectF(r.left(), centre.y() + cote * 0.1, cote, cote * 0.1)
        p.drawText(bas, Qt.AlignmentFlag.AlignCenter, f"Consigne {_fmt(self._consigne)}°")
        libelle = {"heating": "Chauffe", "preheating": "Préchauffe", "idle": "En veille", "off": "Arrêté"}.get(
            self._etat, ""
        )
        if libelle:
            p.setPen(self._chauffe if self._etat in ("heating", "preheating") else self._discret)
            bas2 = QRectF(r.left(), centre.y() + cote * 0.2, cote, cote * 0.1)
            p.drawText(bas2, Qt.AlignmentFlag.AlignCenter, libelle)
        p.end()
