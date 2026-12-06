"""Tests du chargement du catalogue (lots.json) dans my-auto-export/index.html.

Lancement : python3 -m unittest discover tests
Prérequis : pip install playwright && playwright install chromium
"""
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

SITE_DIR = Path(__file__).resolve().parent.parent / "my-auto-export"
ORIGIN = "http://site.test"


def iso(delta):
    return (datetime.now(timezone.utc) + delta).isoformat()


def lot(**overrides):
    base = {
        "reference": "MY-001",
        "make": "Peugeot",
        "model": "3008",
        "status": "open",
        "endsAt": iso(timedelta(days=3)),
        "sourceUrl": "https://fournisseur.example/lot/1",
        "photos": [],
        "bodyType": "SUV",
        "indicativePriceTnd": 85000,
    }
    base.update(overrides)
    return base


class CatalogueTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def open_site(self, body, status=200):
        """Ouvre la page avec un lots.json simulé et attend la fin du chargement."""
        page = self.browser.new_page(bypass_csp=True)
        self.addCleanup(page.close)

        def serve(route):
            path = route.request.url.removeprefix(ORIGIN).split("?")[0]
            if path == "/lots.json":
                payload = body if isinstance(body, str) else json.dumps(body)
                route.fulfill(status=status, body=payload, content_type="application/json")
            elif path in ["/", "/index.html"]:
                route.fulfill(body=(SITE_DIR / "index.html").read_text().replace('data-proposal-only="true"','data-proposal-only="false"'),content_type="text/html")
            elif (SITE_DIR / path.lstrip("/")).is_file():
                route.fulfill(path=SITE_DIR / path.lstrip("/"))
            else:
                route.fulfill(path=SITE_DIR / "index.html")

        page.route(f"{ORIGIN}/**", serve)
        page.goto(f"{ORIGIN}/index.html")
        page.wait_for_function("catalogueEtat !== 'loading'")
        return page

    def test_badge_diagnostic_ne_vient_pas_du_fichier_statique(self):
        page = self.open_site([lot(diagnosticVerified=True)])
        self.assertEqual(page.get_by_text("Diagnostic vérifié par M&Y AUTO EXPORT", exact=True).count(), 0)

    def test_catalogue_vide_affiche_aucun_lot_valide(self):
        page = self.open_site([])
        self.assertEqual(page.text_content("#empty-title"), "Aucun véhicule publié pour le moment")
        self.assertTrue(page.is_hidden("#lot-grid"))

    def test_lots_valides_sont_affiches_et_comptes(self):
        page = self.open_site([
            lot(reference="MY-001", make="Peugeot"),
            lot(reference="MY-002", make="Audi", status="upcoming", endsAt=None),
        ])
        self.assertEqual(page.locator(".lot-card").count(), 2)
        self.assertEqual(page.text_content("#nav-count-all"), "2")
        self.assertEqual(page.text_content("#nav-count-auction"), "2")
        self.assertEqual(page.text_content("#result-count"), "Résultats (2 véhicules)")
        makes = page.eval_on_selector_all("#make option", "opts => opts.map(o => o.value)")
        self.assertEqual(makes, ["", "Audi", "Peugeot"])
        self.assertEqual(page.text_content("#hero-submit"), "Rechercher 2 véhicules")

    def test_recherche_rapide_applique_les_filtres(self):
        page = self.open_site([
            lot(reference="MY-001", make="Peugeot", model="3008", year=2021),
            lot(reference="MY-002", make="Peugeot", model="208", year=2019),
            lot(reference="MY-003", make="Audi", model="A3", year=2022),
        ])
        page.select_option("#hero-make", "Peugeot")
        self.assertEqual(page.eval_on_selector_all("#hero-model option", "o => o.map(x => x.value)"), ["", "208", "3008"])
        self.assertEqual(page.text_content("#hero-submit"), "Rechercher 2 véhicules")
        page.select_option("#hero-year", "2021")
        self.assertEqual(page.text_content("#hero-submit"), "Rechercher 1 véhicule")
        page.click("#hero-submit")
        self.assertEqual(page.locator(".lot-card").count(), 1)
        self.assertIn("MY-001", page.text_content("#lot-grid"))
        self.assertEqual(page.input_value("#make"), "Peugeot")

    def test_filtres_energie_et_prix(self):
        page = self.open_site([
            lot(reference="MY-H", fuel="Hybride (essence / électrique)", indicativePriceTnd=90000),
            lot(reference="MY-D", fuel="Diesel", indicativePriceTnd=150000),
            lot(reference="MY-X", fuel="Hybride", indicativePriceTnd=None),
        ])
        self.assertEqual(page.eval_on_selector_all("#fuel option", "o => o.map(x => x.value)"), ["", "Diesel", "Hybride"])
        page.select_option("#fuel", "Hybride")
        self.assertEqual(page.locator(".lot-card").count(), 2)
        page.select_option("#price-max", "120000")
        self.assertEqual(page.locator(".lot-card").count(), 1)
        page.click("#clear-filters")
        self.assertEqual(page.locator(".lot-card").count(), 3)

    def test_marques_et_arrivages(self):
        photos = [{"url": "photos/a.jpg", "authorized": True}]
        page = self.open_site([lot(reference="MY-1", make="Audi", photos=photos), lot(reference="MY-2", make="BMW")])
        self.assertEqual(page.locator(".recent-card").count(), 1)
        page.click(".brand-chip[data-make='BMW']")
        self.assertEqual(page.locator(".lot-card").count(), 1)
        self.assertIn("MY-2", page.text_content("#lot-grid"))

    def test_lot_en_vente_expire_est_masque(self):
        page = self.open_site([
            lot(reference="MY-ACTIF"),
            lot(reference="MY-EXPIRE", endsAt=iso(timedelta(hours=-1))),
        ])
        self.assertEqual(page.locator(".lot-card").count(), 1)
        self.assertIn("MY-ACTIF", page.text_content("#lot-grid"))
        self.assertNotIn("MY-EXPIRE", page.text_content("#lot-grid"))

    def test_un_lot_invalide_rejette_tout_le_catalogue(self):
        invalides = {
            "source http": lot(sourceUrl="http://fournisseur.example/lot/1"),
            "statut inconnu": lot(status="sold"),
            "sans date de fin": lot(endsAt=None),
            "date illisible": lot(endsAt="bientôt"),
            "sans photos": {k: v for k, v in lot().items() if k != "photos"},
            "sans modèle": lot(model=""),
        }
        for cas, lot_invalide in invalides.items():
            with self.subTest(cas):
                page = self.open_site([lot(reference="MY-OK"), lot_invalide])
                self.assertEqual(page.evaluate("catalogueEtat"), "error")
                self.assertEqual(page.text_content("#empty-title"), "Catalogue momentanément indisponible")
                self.assertEqual(page.locator(".lot-card").count(), 0)

    def test_erreur_reseau_ou_json_invalide_affiche_indisponible(self):
        for cas, (body, status) in {"http 500": ([], 500), "json cassé": ("{oops", 200), "objet": ({}, 200)}.items():
            with self.subTest(cas):
                page = self.open_site(body, status)
                self.assertEqual(page.text_content("#empty-title"), "Catalogue momentanément indisponible")

    def test_seules_les_photos_autorisees_sont_affichees(self):
        page = self.open_site([
            lot(reference="MY-001", photos=[{"url": "https://cdn.example/non.jpg", "authorized": False}]),
            lot(reference="MY-002", photos=[{"url": "https://cdn.example/oui.jpg", "authorized": True}]),
        ])
        sources = page.eval_on_selector_all(".lot-photo img", "imgs => imgs.map(i => i.getAttribute('src'))")
        self.assertEqual(sources, ["https://cdn.example/oui.jpg"])
        self.assertEqual(page.locator(".photo-missing").count(), 1)

    def test_lot_manuel_avec_photo_locale_et_sans_fournisseur(self):
        manuel = lot(reference="MY-LOCAL", photos=[{"url": "photos/MY-LOCAL-1.jpg", "authorized": True}])
        del manuel["sourceUrl"]
        page = self.open_site([manuel])
        self.assertEqual(page.get_attribute(".lot-photo img", "src"), "photos/MY-LOCAL-1.jpg")
        self.assertEqual(page.locator("a.source-link").count(), 0)
        page.click("text=Se renseigner")
        self.assertTrue(page.is_visible("#contact-dialog"))
        self.assertEqual(page.input_value("#request-reference"), "MY-LOCAL")

    def test_pas_de_lien_public_vers_le_fournisseur(self):
        page = self.open_site([lot(reference="MY-SRC")])
        self.assertEqual(page.locator("a.source-link").count(), 0)
        self.assertNotIn("fournisseur.example", page.inner_html("#lot-grid"))
        self.assertEqual(page.locator(".lot-card").get_by_text("Se renseigner").count(), 1)

    def test_liste_courte_puis_voir_plus(self):
        page = self.open_site([lot(reference=f"MY-{i:03d}") for i in range(20)])
        self.assertEqual(page.locator(".lot-card").count(), 6)
        self.assertEqual(page.text_content("#voir-plus"), "Voir 12 véhicules de plus (14 restants)")
        page.focus("#voir-plus")
        page.keyboard.press("Enter")
        self.assertEqual(page.locator(".lot-card").count(), 18)
        self.assertTrue(page.evaluate("document.activeElement.closest('.lot-card') === document.querySelectorAll('.lot-card')[6]"),
                        "focus sur la première carte ajoutée")
        page.click("#voir-plus")
        self.assertEqual(page.locator(".lot-card").count(), 20)
        self.assertTrue(page.locator("#voir-plus").is_hidden())
        page.select_option("#sort", "price-low")
        self.assertEqual(page.locator(".lot-card").count(), 6, "nouveau tri : retour aux 6 premiers")

    def test_mise_a_prix_prime_sur_le_prix_indicatif(self):
        page = self.open_site([lot(startingPriceTnd=150000, indicativePriceTnd=999)])
        self.assertIn("Mise à prix", page.text_content(".lot-price"))
        self.assertIn("150", page.text_content(".lot-price strong"))

    def test_statut_en_stock_sans_date_de_fin(self):
        stock = lot(reference="MY-STOCK", status="stock")
        del stock["endsAt"]
        page = self.open_site([stock, lot(reference="MY-ENCHERE")])
        self.assertEqual(page.evaluate("catalogueEtat"), "ready")
        self.assertEqual(page.text_content("#nav-count-stock"), "1")
        page.click("[data-nav='stock']")
        self.assertEqual(page.locator(".lot-card").count(), 1)
        self.assertEqual(page.text_content(".lot-status"), "En stock")

    def test_enlevement_affiche_sur_chaque_annonce(self):
        page = self.open_site([
            lot(reference="MY-A", availableFrom="2026-11-15", pickupLocation="Tunis", seller="M&Y AUTO EXPORT"),
            lot(reference="MY-B", availableFrom="Immédiatement"),
            lot(reference="MY-C"),
        ])
        cartes = page.locator(".lot-card")
        complet = cartes.filter(has_text="MY-A").locator(".pickup-lines").text_content()
        self.assertIn("15 novembre 2026", complet)
        self.assertIn("Tunis", complet)
        self.assertIn("M&Y AUTO EXPORT", complet)
        # Cartes : seules les lignes renseignées ; la fiche détaillée garde « À confirmer ».
        partiel = cartes.filter(has_text="MY-B").locator(".pickup-lines").text_content()
        self.assertIn("Immédiatement", partiel)
        self.assertEqual(partiel.count("À confirmer"), 0)
        self.assertEqual(cartes.filter(has_text="MY-C").locator(".pickup-lines").count(), 0)
        cartes.filter(has_text="MY-A").get_by_text("Voir la fiche").click()
        self.assertIn("Tunis", page.text_content("#lot-dialog .pickup-lines"))

    def test_reserve_et_achat_immediat(self):
        page = self.open_site([lot(reference="MY-9", startingPriceTnd=150000, reservePriceTnd=195000, buyNowPriceTnd=230000)])
        lignes = page.text_content(".price-lines")
        self.assertIn("Prix de réserve", lignes)
        self.assertIn("195", lignes)
        self.assertIn("Achat immédiat", lignes)
        page.click(".buy-now")
        self.assertTrue(page.is_visible("#contact-dialog"))
        self.assertEqual(page.input_value("#request-reference"), "MY-9")
        self.assertIn("achat immédiat", page.input_value("#request-message"))

    def test_sans_achat_immediat_pas_de_bouton(self):
        page = self.open_site([lot(startingPriceTnd=150000, reservePriceTnd=195000)])
        self.assertEqual(page.locator(".buy-now").count(), 0)
        self.assertNotIn("Achat immédiat", page.text_content(".price-lines"))

    def test_fiche_affiche_galerie_et_caracteristiques(self):
        photos = [{"url": f"photos/MY-1-{i}.jpg", "authorized": True} for i in (1, 2, 3)]
        page = self.open_site([lot(photos=photos, specs=[["Transmission", "4x4 Rock-Trac"]])])
        self.assertEqual(page.text_content(".photo-count"), "3 photos")
        page.click("text=Voir la fiche")
        self.assertTrue(page.is_visible("#lot-dialog"))
        self.assertEqual(page.locator("[data-thumb]").count(), 3)
        page.click("[data-thumb='2']")
        self.assertEqual(page.get_attribute("#gallery-image", "src"), "photos/MY-1-3.jpg")
        self.assertIn("4x4 Rock-Trac", page.text_content(".spec-list"))
        page.click("#lot-dialog [data-close]")
        self.assertFalse(page.is_visible("#lot-dialog"))

    def test_photo_hors_du_dossier_photos_est_ignoree(self):
        page = self.open_site([lot(photos=[{"url": "../secret.jpg", "authorized": True}])])
        self.assertEqual(page.locator(".lot-photo img").count(), 0)

    def test_donnees_du_catalogue_sont_echappees(self):
        page = self.open_site([lot(make='<img src=x onerror="window.pwned=1">')])
        self.assertIsNone(page.evaluate("window.pwned"))
        self.assertIn("<img src=x", page.text_content(".lot-title"))


if __name__ == "__main__":
    unittest.main()
