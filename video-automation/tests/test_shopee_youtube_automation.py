from __future__ import annotations

import json
import os
import sys
import unittest
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "video-automation" / "affiliate"))

import generate_shopee_video as shopee
import fetch_shopee_products as feed
import upload_youtube


class ShopeeYouTubeAutomationTests(unittest.TestCase):
    def test_ten_daily_slots_keep_manual_test_slot_out_of_cron(self):
        self.assertGreaterEqual(len(feed.KEYWORDS), 11)
        self.assertEqual(len(shopee.SCHEDULE), 11)
        self.assertEqual(
            shopee.SCHEDULE,
            [(8, 0), (9, 30), (11, 0), (12, 30), (14, 0),
             (15, 30), (17, 0), (18, 30), (20, 0), (21, 30), (16, 30)],
        )
        workflow = (ROOT / ".github" / "workflows" / "youtube-shopee.yml").read_text(encoding="utf-8")
        dispatcher = (ROOT / ".github" / "workflows" / "shopee-schedule-dispatcher.yml").read_text(encoding="utf-8")
        self.assertIn('cron: "3 11 * * *"', workflow)
        for hour, minute in shopee.SCHEDULE[:10]:
            self.assertRegex(workflow, rf"\({hour},\s*{minute}\)")
        self.assertNotRegex(workflow, r"\(16,\s*30\)")
        self.assertEqual(workflow.count('    - cron: "'), 10)
        # O gatilho de teste único de 30/11 foi removido (nunca publicar por push).
        self.assertNotIn('ONE_TIME_1945_TEST', workflow)
        self.assertNotIn('45 22 30 11', workflow)
        self.assertIn('SCHEDULE_CRON', workflow)
        self.assertIn("  schedule:", workflow)
        self.assertNotIn("  schedule:", dispatcher)
        self.assertIn("accept runs up to 60 minutes", workflow)
        self.assertIn("matching.sort(key=lambda item: item[0], reverse=True)", workflow)
        self.assertIn("should_publish", workflow)
        uploader = (ROOT / "video-automation" / "affiliate" / "upload_youtube.py").read_text(encoding="utf-8")
        self.assertIn("choices=range(1, 12)", uploader)
        self.assertIn("def verify_uploaded_video(", uploader)
        self.assertIn("YOUTUBE_UPLOAD_VERIFIED:", uploader)
        self.assertIn("videos().list", uploader)

    def test_product_title_overrides_broad_category_bucket(self):
        self.assertEqual(
            shopee.infer_product_category(
                "KIT De 100 á 300 Tampas De Plástico Descartável Para Alimento",
                "casa e decoração",
            ),
            "cozinha",
        )
        self.assertEqual(
            shopee.infer_product_category("Coleira para cachorro", "pet"),
            "pet",
        )
        self.assertEqual(
            shopee.infer_product_category("Parafusadeira Furadeira 1X Bateria 25V", "moda"),
            "ferramentas",
        )

    def test_shopee_seo_title_uses_short_product_label_not_full_listing_name(self):
        seller_title = "Amplificador De Imagem Da Tela Do Celular Lupa 3D 21,6CM*16,6CM*2,7CM"
        display_name = shopee.build_display_product_name(seller_title)
        title = shopee.build_product_seo_title(seller_title, "celulares e acessórios")
        intro = shopee.build_product_keyword_intro(seller_title, "celulares e acessórios")
        self.assertEqual(display_name, "Lupa 3D para Tela de Celular")
        self.assertLessEqual(len(title), 80)
        self.assertNotIn("21,6CM", title)
        self.assertNotIn(seller_title, title)
        self.assertNotIn(seller_title, intro)
        self.assertIn(display_name, intro)

    def test_shopee_book_listing_uses_short_book_title_and_paper_category(self):
        seller_title = "Simples e Complexos - Visão Espírita de Temas Diversos autor Alessandro Viana Vieira de Paula"
        self.assertEqual(shopee.build_display_product_name(seller_title), "Livro Simples e Complexos")
        keyword = shopee.infer_product_category(seller_title, "alessandro vieira")
        self.assertEqual(keyword, "papelaria")
        self.assertEqual(
            shopee.build_product_seo_title(seller_title, keyword),
            "Livro Simples e Complexos | papelaria",
        )

    def test_shopee_product_display_name_removes_measurement_noise(self):
        display_name = shopee.build_display_product_name(
            "Organizador Multiuso de Cozinha 30cm x 20cm com 5 Divisórias"
        )
        self.assertNotIn("30cm", display_name.lower())
        self.assertNotIn("20cm", display_name.lower())
        self.assertLessEqual(len(display_name), 52)

    def test_primary_product_keyword_is_spoken_and_in_seo_title(self):
        name = "Air Fryer Digital 5 Litros"
        keyword = "air fryer"
        intro = shopee.build_product_keyword_intro(name, keyword)
        title = shopee.build_product_seo_title(name, keyword)
        self.assertIn(keyword, intro.casefold())
        # Nome curto sem medidas/volume (regra da thumbnail e do título).
        self.assertIn("Air Fryer Digital", intro)
        self.assertNotIn("Litros", intro)
        self.assertTrue(title.casefold().endswith(" | " + keyword))
        self.assertLessEqual(len(title), 100)

    def test_upload_requires_primary_keyword_in_spoken_subtitles(self):
        with tempfile.TemporaryDirectory() as directory:
            subtitles = Path(directory) / "voice.srt"
            subtitles.write_text("1\n00:00:00,000 --> 00:00:03,000\nNa categoria air fryer, conheça o produto.\n", encoding="utf-8")
            keyword = "air fryer"
            upload_youtube.validate_spoken_keyword(subtitles, {"primary_keyword": keyword, "spoken_keyword": keyword})
            with self.assertRaisesRegex(RuntimeError, "não aparece na legenda"):
                upload_youtube.validate_spoken_keyword(subtitles, {"primary_keyword": "keyword ausente", "spoken_keyword": "keyword ausente"})

    def test_money_formatting(self):
        self.assertEqual(shopee.money(1234.5), "R$ 1.234,50")

    def test_storyboard_creates_and_renders_four_scene_product_video(self):
        with tempfile.TemporaryDirectory() as folder:
            output_dir = Path(folder)
            product_image = output_dir / "product.jpg"
            Image.new("RGB", (900, 900), (230, 230, 230)).save(product_image)
            visual_variants = shopee.create_product_visual_variants(product_image, output_dir)
            slides = shopee.make_story_slides(
                "Produto de teste", "cozinha", product_image, output_dir,
                "Pode trazer praticidade para a rotina.", gallery_images=visual_variants
            )
            self.assertEqual(len(slides), 4)
            audio = output_dir / "silent.wav"
            subprocess.run([
                "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                "-i", "sine=frequency=440:sample_rate=44100:duration=12", "-t", "12", str(audio)
            ], check=True)
            subtitles = output_dir / "voice.srt"
            shopee.build_srt("Conheça o produto. Link na descrição.", 12.0, subtitles)
            video = output_dir / "story.mp4"
            shopee.render_story_video(slides, audio, subtitles, video, 12.0)
            self.assertTrue(video.is_file())
            self.assertGreater(video.stat().st_size, 100_000)
            probe = subprocess.run([
                "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
                "-show_entries", "stream=width,height,nb_read_frames", "-of", "json", str(video),
            ], capture_output=True, text=True, check=True)
            stream = json.loads(probe.stdout)["streams"][0]
            self.assertEqual((stream["width"], stream["height"]), (1920, 1080))
            # A imagem precisa cobrir toda a narração (30 fps x 12 s), não só o começo.
            self.assertGreaterEqual(int(stream["nb_read_frames"]), 340)

    def test_thumbnail_is_product_first_and_1280x720(self):
        with tempfile.TemporaryDirectory() as folder:
            output_dir = Path(folder)
            product = output_dir / "product.jpg"
            gallery = [output_dir / f"gallery-{index}.jpg" for index in range(2)]
            thumbnail = output_dir / "thumbnail.jpg"
            Image.new("RGB", (700, 700), (210, 90, 40)).save(product)
            Image.new("RGB", (700, 500), (40, 150, 90)).save(gallery[0])
            Image.new("RGB", (500, 700), (60, 90, 190)).save(gallery[1])
            shopee.make_product_thumbnail(
                product, "Kit de tampas plásticas para alimentos", thumbnail,
                product_visuals=gallery,
            )
            with Image.open(thumbnail) as result:
                self.assertEqual(result.size, (1280, 720))
                self.assertEqual(result.format, "JPEG")

    def test_narration_does_not_disclose_trends_or_affiliate_commission(self):
        source = (ROOT / "video-automation" / "affiliate" / "generate_shopee_video.py").read_text(encoding="utf-8")
        narration_block = source.split("    narration = (", 1)[1].split("\n    )", 1)[0].lower()
        self.assertNotIn("google trends", narration_block)
        self.assertNotIn("comissão", narration_block)
        self.assertNotIn("afiliado", narration_block)

    def test_clean_product_name_removes_seller_kit_disclaimer(self):
        self.assertEqual(
            shopee.clean_product_name("Conjunto de relógio e joias, Kit's podem conter colar, pulseira, brincos e anel(NÃO ACOMPANHA C..."),
            "Conjunto de relógio e joias",
        )
        self.assertEqual(
            shopee.clean_product_name("Tênis esportivo masculino tamanho 42"),
            "Tênis esportivo masculino tamanho 42",
        )

    def test_clean_product_name_removes_recognizable_shop_suffix(self):
        self.assertEqual(
            shopee.clean_product_name(
                "Forma Pão de Mel No1 Forminha Aço Flandres Kit 60 Unidades 5 cm Doce Recheado Mini Bolo Marília Util",
                "Marília Utilidades Domésticas",
            ),
            "Forma Pão de Mel No1 Forminha Aço Flandres Kit 60 Unidades 5 cm Doce Recheado Mini Bolo",
        )
        self.assertEqual(
            shopee.clean_product_name("Cafeteira Marília", "Marília Store"),
            "Cafeteira Marília",
        )

    def test_single_official_photo_creates_four_honest_visual_crops(self):
        with tempfile.TemporaryDirectory() as folder:
            output_dir = Path(folder)
            primary = output_dir / "primary.jpg"
            source = Image.new("RGB", (900, 900), (230, 230, 230))
            draw = ImageDraw.Draw(source)
            draw.rectangle((0, 0, 449, 449), fill=(220, 60, 60))
            draw.rectangle((450, 0, 899, 449), fill=(60, 180, 80))
            draw.rectangle((0, 450, 449, 899), fill=(60, 90, 220))
            draw.rectangle((450, 450, 899, 899), fill=(230, 180, 40))
            source.save(primary)
            variants = shopee.create_product_visual_variants(primary, output_dir)
            self.assertEqual(len(variants), 4)
            self.assertEqual(variants[0], primary)
            self.assertTrue(all(path.is_file() for path in variants))
            self.assertEqual(len({path.name for path in variants}), 4)
            image_bytes = [path.read_bytes() for path in variants]
            self.assertEqual(len(set(image_bytes)), 4)

    def test_public_product_gallery_downloads_only_shopee_cdn_images(self):
        import io

        with tempfile.TemporaryDirectory() as folder:
            output_dir = Path(folder)
            primary = output_dir / "primary.jpg"
            Image.new("RGB", (500, 500), (230, 230, 230)).save(primary)
            image_buffer = io.BytesIO()
            Image.new("RGB", (600, 600), (120, 180, 220)).save(image_buffer, format="JPEG")
            image_bytes = image_buffer.getvalue()

            class FakeResponse:
                def __init__(self, url, text="", content=b"", content_type="text/html"):
                    self.url = url
                    self.text = text
                    self.content = content
                    self.headers = {"Content-Type": content_type}

                def raise_for_status(self):
                    return None

            page = FakeResponse(
                "https://shopee.com.br/product/123/456",
                text='<script>{"images":["gallery-photo-1","gallery-photo-2"]}</script>',
            )
            photo1 = FakeResponse(
                "https://down-br.img.susercontent.com/file/gallery-photo-1",
                content=image_bytes, content_type="image/jpeg",
            )
            photo2_buffer = io.BytesIO()
            Image.new("RGB", (600, 600), (220, 150, 100)).save(photo2_buffer, format="JPEG")
            photo2 = FakeResponse(
                "https://down-br.img.susercontent.com/file/gallery-photo-2",
                content=photo2_buffer.getvalue(), content_type="image/jpeg",
            )
            with patch.object(shopee.requests, "get", side_effect=[page, photo1, photo2]) as request:
                gallery = shopee.fetch_product_gallery_images(
                    "https://shopee.com.br/product/123/456", "456", output_dir, primary
                )
            self.assertEqual(len(gallery), 3)
            self.assertEqual(gallery[0], primary)
            self.assertTrue(gallery[1].is_file())
            self.assertTrue(gallery[2].is_file())
            self.assertEqual(request.call_count, 3)

    def test_product_gallery_rejects_non_shopee_product_urls(self):
        with tempfile.TemporaryDirectory() as folder:
            primary = Path(folder) / "primary.jpg"
            Image.new("RGB", (500, 500), (230, 230, 230)).save(primary)
            with patch.object(shopee.requests, "get") as request:
                gallery = shopee.fetch_product_gallery_images(
                    "https://example.com/product/123", "123", Path(folder), primary
                )
            self.assertEqual(gallery, [primary])
            request.assert_not_called()

    def test_generator_never_uses_images_from_outside_the_product_listing(self):
        # Regra 2 do canal: nada de Openverse/Wikimedia (imagens de outros produtos).
        source = (ROOT / "video-automation" / "affiliate" / "generate_shopee_video.py").read_text(encoding="utf-8")
        self.assertNotIn("openverse", source.lower())
        self.assertNotIn("wikimedia", source.lower())
        self.assertFalse(hasattr(shopee, "search_similar_images"))

    def test_product_gallery_uses_only_the_listing_image_array(self):
        import io

        with tempfile.TemporaryDirectory() as folder:
            output_dir = Path(folder)
            primary = output_dir / "primary.jpg"
            Image.new("RGB", (500, 500), (230, 230, 230)).save(primary)
            buffer = io.BytesIO()
            Image.new("RGB", (600, 600), (120, 180, 220)).save(buffer, format="JPEG")

            class FakeResponse:
                def __init__(self, url, text="", content=b"", content_type="text/html"):
                    self.url, self.text, self.content = url, text, content
                    self.headers = {"Content-Type": content_type}

                def raise_for_status(self):
                    return None

            page_html = (
                '<script>{"recommend":{"images":["outroproduto1","outroproduto2"]},'
                '"item":{"images":["fotoprincipal1","fotodetalhe22"]}}</script>'
                '<img src="https://down-br.img.susercontent.com/file/bannerdaloja9">'
            )
            requested = []

            def fake_get(url, **kwargs):
                requested.append(url)
                if "shopee.com.br/product" in url:
                    return FakeResponse(url, text=page_html)
                return FakeResponse(url, content=buffer.getvalue() if "fotodetalhe22" in url else b"", content_type="image/jpeg")

            with patch.object(shopee.requests, "get", side_effect=fake_get):
                shopee.fetch_product_gallery_images(
                    "https://shopee.com.br/product/1/2", "2", output_dir, primary,
                    primary_image_url="https://down-br.img.susercontent.com/file/fotoprincipal1",
                )
            image_requests = [url for url in requested if "susercontent" in url]
            self.assertTrue(image_requests)
            self.assertTrue(all("fotoprincipal1" in url or "fotodetalhe22" in url for url in image_requests))

    def test_display_name_drops_seller_quantity_options(self):
        self.assertEqual(
            shopee.build_display_product_name(
                "2/5/10 Pcs Capa Celular Bolsa Case A Prova D'água Transparente Cor Universal Praia"
            ),
            "Capa Celular Bolsa Case A Prova D'água",
        )
        self.assertEqual(
            shopee.build_display_product_name("1/2/5 PCS Suportes Práticos De Controle Remoto, Suportes De Parede"),
            "Suportes Práticos De Controle Remoto",
        )
        self.assertEqual(shopee.build_display_product_name("Mini Processador Elétrico"), "Mini Processador Elétrico")

    def test_newest_mode_ranks_most_recent_offers_first(self):
        # itemId da Shopee é crescente: ID maior = anúncio mais novo.
        old_hit = {"item_id": "21598077638", "name": "Garrafa Térmica Inox", "sales": 90000, "rating": 4.9}
        new_item = {"item_id": "58212431677", "name": "Mini Processador Elétrico", "sales": 15, "rating": 4.7}
        new_bad = {"item_id": "58300000000", "name": "Fone Bluetooth Sem Fio", "sales": 5, "rating": 3.1}
        no_sales = {"item_id": "58400000000", "name": "Organizador De Gaveta", "sales": 0}
        ranked = feed.rank_products([old_hit, new_bad, no_sales, new_item], mode="newest")
        self.assertEqual([item["item_id"][:3] for item in ranked], ["582", "215", "584", "583"])
        # Nos modos Trends/mais vendidos a pontuação (vendas etc.) continua mandando.
        self.assertEqual(feed.rank_products([new_item, old_hit])[0]["item_id"], "21598077638")
        self.assertIn("periodStartTime", json.loads(feed.build_payload("cozinha"))["query"])

    def test_daily_rotation_alternates_trends_best_sellers_and_new(self):
        modes = [feed.discovery_mode_for_slot(slot) for slot in range(1, 11)]
        self.assertEqual(modes[:3], ["google_trends", "best_selling", "recent"])
        self.assertEqual(modes.count("google_trends"), 4)
        self.assertEqual(modes.count("best_selling"), 3)
        self.assertEqual(modes.count("recent"), 3)

    def test_display_name_drops_volume_lists_but_keeps_color_pairs(self):
        self.assertEqual(shopee.build_display_product_name("Garrafa Inox Térmica 1L/ 1,5L/ 2L/ 3L"), "Garrafa Inox Térmica")
        self.assertEqual(shopee.build_display_product_name("Garrafa Inox Térmica 500ML/ 750ML/ 1L"), "Garrafa Inox Térmica")
        self.assertEqual(shopee.build_display_product_name("Torneira Inox Prata/Preto Com Chuveiro"),
                         "Torneira Inox Prata/Preto Com Chuveiro")

    def test_category_comes_from_title_not_from_a_wrong_search_bucket(self):
        self.assertEqual(shopee.infer_product_category("Avião A Jato De Combate De Espuma", "cozinha"), "brinquedos")
        self.assertEqual(shopee.infer_product_category("Biquíni cortininha fita Plus size", ""), "moda")
        self.assertEqual(shopee.infer_product_category("Kit 3 Saquinhos Maternidade Viagem", "organização"), "bebês e crianças")
        self.assertEqual(shopee.infer_product_category("Organizador De Gaveta Colmeia", "cozinha"), "organização")
        self.assertEqual(shopee.infer_product_category("Produto Genérico Bonito", "cozinha"), "achadinhos shopee")

    def test_product_ranking_prefers_sales_rating_and_commission(self):
        weak = {"item_id": "1", "name": "Garrafa Térmica Inox", "sales": 20, "rating": 4.5, "commission_rate": "0.03", "keyword": "cozinha"}
        strong = {"item_id": "2", "name": "Mini Processador Elétrico", "sales": 9000, "rating": 4.9, "commission_rate": "0.08", "keyword": "cozinha"}
        bad_rating = {"item_id": "3", "name": "Fone Bluetooth Sem Fio", "sales": 50000, "rating": 3.6, "commission_rate": "0.1", "keyword": "cozinha"}
        ranked = feed.rank_products([weak, bad_rating, strong, dict(strong)])
        self.assertEqual([item["item_id"] for item in ranked], ["2", "1", "3"])
        self.assertGreater(ranked[0]["quality_score"], ranked[1]["quality_score"])

    def test_clean_product_name_removes_duplicate_quantity_range(self):
        self.assertEqual(
            shopee.clean_product_name(
                "KIT De 100 á 300 Tampas De Plástico Descartável Para Alimento Com 100 Ate 300 Unidades"
            ),
            "KIT De 100 á 300 Tampas De Plástico Descartável Para Alimento",
        )

    def test_image_matching_ignores_numbers_and_generic_catalog_words(self):
        product_terms = shopee.image_match_words(
            "KIT De 100 á 300 Tampas De Plástico Descartável Para Alimento Com 100 Ate 300 Unidades"
        )
        unrelated_car = shopee.image_match_words("Alternative Cars Swallow 100 kit car at Te Papa")
        unrelated_mortar = shopee.image_match_words(
            "A copper alloy Iron Age to Roman cosmetic mortar dating to 100 BC AD 300"
        )
        self.assertFalse(product_terms & unrelated_car)
        self.assertFalse(product_terms & unrelated_mortar)
        self.assertTrue({"tampas", "plastico", "descartavel", "alimento"} <= product_terms)

    def test_safe_product_id(self):
        self.assertEqual(shopee.safe_id("123/45?"), "123-45-")

    def test_official_api_payload_uses_selected_keyword(self):
        payload = json.loads(feed.build_payload("cozinha"))
        self.assertIn('productOfferV2(keyword: "cozinha"', payload["query"])
        self.assertIn("offerLink", payload["query"])
        self.assertIn("listType: 0", payload["query"])

    def test_publication_discovery_cycles_trends_best_selling_and_recent(self):
        self.assertEqual(
            [feed.discovery_mode_for_slot(slot) for slot in range(1, 11)],
            ["google_trends", "best_selling", "recent", "google_trends", "best_selling",
             "recent", "google_trends", "best_selling", "recent", "google_trends"],
        )

    def test_official_api_payload_supports_sales_and_recent_sorting(self):
        best_selling = json.loads(feed.build_payload("cozinha", sort_type=2))
        recent = json.loads(feed.build_payload("cozinha", sort_type=1))
        self.assertIn("sortType: 2", best_selling["query"])
        self.assertIn("sortType: 1", recent["query"])
        with self.assertRaises(ValueError):
            feed.build_payload("cozinha", sort_type=5)

    def test_api_response_keeps_only_real_affiliate_offers(self):
        root = {"data": {"productOfferV2": {"nodes": [
            {"itemId": "123", "productName": "Produto real", "imageUrl": "https://img.example/a.jpg", "offerLink": "https://shopee.com.br/offer", "productLink": "https://shopee.com.br/product", "priceMin": "19.90"},
            {"itemId": "456", "productName": "Sem link", "imageUrl": "https://img.example/b.jpg", "offerLink": "http://inseguro.example/offer"},
            {"itemId": "x", "productName": "ID inválido", "imageUrl": "https://img.example/c.jpg", "offerLink": "https://shopee.com.br/offer"}
        ]}}}
        products = feed.normalize_products(root, "cozinha")
        self.assertEqual(len(products), 1)
        self.assertEqual(products[0]["item_id"], "123")
        self.assertEqual(products[0]["affiliate_url"], "https://shopee.com.br/offer")
        self.assertEqual(products[0]["keyword"], "cozinha")

    def test_transient_system_error_is_retried_until_offer_is_returned(self):
        valid = {"data": {"productOfferV2": {"nodes": [
            {"itemId": "123", "productName": "Produto", "imageUrl": "https://img.example/a.jpg",
             "offerLink": "https://shopee.com.br/offer", "productLink": "https://shopee.com.br/product"}
        ]}}}
        transient = {"errors": [{"message": "System Error"}]}
        response = type("Response", (), {
            "status_code": 200,
            "raise_for_status": lambda self: None,
            "json": lambda self: responses.pop(0),
        })()
        responses = [transient, transient, valid]
        with patch.object(feed.requests, "post", return_value=response) as post, patch.object(feed.time, "sleep"):
            products = feed.fetch_products("cozinha", "app-id", "app-secret")
        self.assertEqual(post.call_count, 3)
        self.assertEqual(products[0]["item_id"], "123")

    def test_keyword_system_error_falls_back_to_global_real_affiliate_offers(self):
        valid = {"data": {"productOfferV2": {"nodes": [
            {"itemId": "789", "productName": "Oferta real", "imageUrl": "https://img.example/c.jpg",
             "offerLink": "https://shopee.com.br/offer3", "productLink": "https://shopee.com.br/product3"}
        ]}}}
        transient = {"errors": [{"message": "error [10000]: System Error"}]}
        responses = [transient, transient, transient, valid]
        response = type("Response", (), {
            "status_code": 200,
            "raise_for_status": lambda self: None,
            "json": lambda self: responses.pop(0),
        })()
        with patch.object(feed.requests, "post", return_value=response) as post, patch.object(feed.time, "sleep"):
            products = feed.fetch_products("cozinha", "app-id", "app-secret", sort_type=1)
        self.assertEqual(post.call_count, 4)
        self.assertEqual(products[0]["item_id"], "789")
        # Oferta global não é da categoria pedida: a categoria vem do título do produto.
        self.assertEqual(products[0]["keyword"], "")
        self.assertEqual(shopee.infer_product_category("Parafusadeira Furadeira 25V", ""), "ferramentas")

    def test_shopee_retries_repeated_system_errors_with_backoff(self):
        valid = {"data": {"productOfferV2": {"nodes": [
            {"itemId": "456", "productName": "Produto teste", "imageUrl": "https://img.example/b.jpg",
             "offerLink": "https://shopee.com.br/offer2", "productLink": "https://shopee.com.br/product2"}
        ]}}}
        transient = {"errors": [{"message": "error [10000]: System Error"}]}
        responses = [transient, transient, transient, transient, valid]
        response = type("Response", (), {
            "status_code": 200,
            "raise_for_status": lambda self: None,
            "json": lambda self: responses.pop(0),
        })()
        with patch.object(feed.requests, "post", return_value=response) as post, patch.object(feed.time, "sleep") as sleep:
            products = feed.fetch_products("cozinha", "app-id", "app-secret")
        self.assertEqual(post.call_count, 5)
        self.assertEqual(sleep.call_count, 3)
        self.assertEqual(products[0]["item_id"], "456")

    def test_shopee_requires_its_dedicated_oauth_token(self):
        with patch.dict(os.environ, {
            "YOUTUBE_CLIENT_ID": "client-id",
            "YOUTUBE_CLIENT_SECRET": "client-secret",
            "YOUTUBE_REFRESH_TOKEN": "another-channel-token",
        }, clear=True):
            with self.assertRaisesRegex(RuntimeError, "YOUTUBE_REFRESH_TOKEN_SHOPEE"):
                upload_youtube.youtube_client("shopee")

    def test_shopee_uses_only_its_dedicated_oauth_token(self):
        with patch.dict(os.environ, {
            "YOUTUBE_CLIENT_ID": "client-id",
            "YOUTUBE_CLIENT_SECRET": "client-secret",
            "YOUTUBE_REFRESH_TOKEN": "another-channel-token",
            "YOUTUBE_REFRESH_TOKEN_SHOPEE": "shopee-only-token",
        }, clear=True), patch.object(upload_youtube, "Credentials") as credentials, patch.object(upload_youtube, "Request"), patch.object(upload_youtube, "build"):
            upload_youtube.youtube_client("shopee")
            self.assertEqual(credentials.call_args.kwargs["refresh_token"], "shopee-only-token")



    def test_google_trends_rss_extracts_unique_brazil_topics(self):
        class FakeResponse:
            content = b"""<rss><channel><item><title>air fryer</title></item><item><title>air fryer</title></item><item><title>fone bluetooth</title></item></channel></rss>"""
            def raise_for_status(self):
                return None
        with patch.object(feed.requests, "get", return_value=FakeResponse()) as request:
            topics = feed.fetch_google_trends("BR", limit=2)
        self.assertEqual(topics, ["air fryer", "fone bluetooth"])
        self.assertEqual(request.call_args.kwargs["params"], {"geo": "BR"})

    def test_google_trends_only_selects_products_matching_the_trend(self):
        matching = {
            "item_id": "123", "name": "Air Fryer Digital 5 Litros",
            "sales": 950, "commission_rate": 0.08,
            "affiliate_url": "https://shopee.com.br/affiliate/123",
        }
        unrelated = {
            "item_id": "456", "name": "Capa para celular",
            "sales": 5000, "commission_rate": 0.10,
            "affiliate_url": "https://shopee.com.br/affiliate/456",
        }
        with patch.object(feed, "fetch_google_trends", return_value=["air fryer"]), patch.object(
            feed, "fetch_products", return_value=[matching.copy(), unrelated.copy()]
        ):
            products, checked = feed.fetch_trending_products("id", "secret", limit=1)
        self.assertEqual(checked, ["air fryer"])
        self.assertEqual([p["item_id"] for p in products], ["123"])
        self.assertEqual(products[0]["trending_topic"], "air fryer")
        self.assertEqual(products[0]["discovery_source"], "Google Trends BR + Shopee Affiliate API")

    def test_google_trends_rejects_date_and_generic_single_word_matches(self):
        self.assertEqual(feed.trend_tokens("8 de janeiro"), set())
        self.assertEqual(feed.trend_tokens("diario do nordeste"), set())
        self.assertEqual(feed.trend_tokens("décimo terceiro salário"), {"decimo", "terceiro", "salario"})

    def test_google_trends_requires_all_meaningful_terms(self):
        partial = {"item_id": "1", "name": "Imã Rio de Janeiro MDF", "sales": 100}
        exact = {"item_id": "2", "name": "Air Fryer Digital 5 Litros", "sales": 50}
        with patch.object(feed, "fetch_google_trends", return_value=["air fryer"]), patch.object(
            feed, "fetch_products", return_value=[partial.copy(), exact.copy()]
        ):
            products, checked = feed.fetch_trending_products("id", "secret", limit=1)
        self.assertEqual(checked, ["air fryer"])
        self.assertEqual([p["item_id"] for p in products], ["2"])

    def test_trend_products_are_ranked_by_shopee_sales(self):
        first = {"item_id": "1", "name": "fone bluetooth sem fio", "sales": 10, "commission_rate": 0.2}
        second = {"item_id": "2", "name": "fone bluetooth premium", "sales": 500, "commission_rate": 0.05}
        with patch.object(feed, "fetch_google_trends", return_value=["fone bluetooth"]), patch.object(
            feed, "fetch_products", return_value=[first, second]
        ):
            products, _ = feed.fetch_trending_products("id", "secret", limit=1)
        self.assertEqual(products[0]["item_id"], "2")

if __name__ == "__main__":
    unittest.main()

