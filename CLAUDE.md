# Canal 2 — Achadinhos Shopee (youtube-shopee-automacao)

Instruções para o Claude Code neste repositório. O modelo de referência é o canal
Instagram (`youtube-instagram-automacao`): copie de lá o **padrão** (post automático,
thumbnails, SEO), mas com o **estilo e as regras deste canal**. Não mexer nos outros repositórios daqui.

## O canal
- YouTube: "Achadinhos Shopee" (`UC3LvNIrhBVC-BLrbQFjNjfA`). Vídeos de produtos da Shopee com link de afiliado.
- Objetivo: busca → clique no **link de afiliado na 1ª linha da descrição** → compra.
- Horários (Brasília): 08:00 09:30 11:00 12:30 14:00 15:30 17:00 18:30 20:00 21:30 — slots 1–10. **Slot 11 = testes.**
- Agenda diária **variável** (desde 2026-12-13): cada dia publica de 5 a 10 horários (`daily_plan.py`), nunca a mesma
  quantidade do dia anterior; horizontal + Short no 1º, 3º, 5º… horário ativo do dia, nos outros só o Short (ocupa o
  marcador do horário). Agenda cheia (antes do experimento) = 10 Shorts + 5 horizontais em 1,3,5,7,9.
- Experimento de quantidade: `posting-analysis.yml` (disparado 1x/dia pelo heartbeat) mede as visualizações de cada dia
  com 3 dias de idade (`seo/posting_analysis.py`), grava `seo/posting-experiment.json` (planos de hoje +2 dias, nunca
  mudam) e `seo/RELATORIO-QUANTIDADE-shopee.md` (com origem do tráfego e views diárias do canal via YouTube Analytics,
  escopo `yt-analytics.readonly`). Exploração ≥ 3 dias por quantidade, depois 80% melhor / 20% teste.
  Publicador e monitor pulam horários fora do plano (`DAILY_PLAN_SKIP`).

## Pipeline (o que já funciona)
| Etapa | Arquivo |
|---|---|
| Produtos (API de afiliados Shopee) | `video-automation/affiliate/fetch_shopee_products.py` (secrets `SHOPEE_APP_ID`, `SHOPEE_APP_SECRET`); rodízio diário por horário: Trends (slots 1,4,7,10 — 1º **radar viral**, depois Google Trends, depois mais vendidos), mais vendidos (2,5,8), novos (3,6,9); `rank_products()` ordena por pontuação (vendas, avaliação ≥ 4,2, comissão, nome) ou, no modo novos, pelo anúncio mais novo (`itemId` maior, com ao menos 1 venda) |
| Vídeo, narração e SEO | `generate_shopee_video.py` (4 cenas laranja com 1 foto oficial grande por cena, zoom lento e transições; galeria só da lista `images` do próprio anúncio; nome limpo `build_display_product_name`) |
| Pesquisa de busca (YouTube Agent Skill) | `youtube_agent_research.py` (mesmo arquivo dos 3 canais; perfil Shopee em `CHANNEL_PROFILES`) |
| Radar viral (YouTube Agent Skill) | `viral_shorts()` busca Shorts BR do nicho dos últimos 7 dias (`viral_queries`, ordem por views/hora, OAuth do canal, ~600 unidades/dia, só metadados — nunca baixa vídeo de terceiros); link da Shopee na descrição do Short → produto exato (itemId); senão `viral_product_phrase()` extrai o nome do produto do título/descrição e `fetch_viral_products()` cruza com a API da Shopee (título do anúncio com as palavras do produto, ≥ 10 vendas, avaliação ≥ 4,2). Cache diário `radar-viral-v2-AAAA-MM-DD.json` no arquivo do mês. Desligar: `SHOPEE_VIRAL_RADAR=0`. Teste: input `discovery=google_trends` no slot 11. O relatório semanal de SEO lista os Shorts virais |
| Thumbnail | `thumbnails.py` → `make_shopee_thumbnail()` |
| Shorts (mesmo produto, vertical 1080x1920) | `shorts.py` + `build_short_package()`; formato "nativo": foto oficial em tela cheia (fundo = mesma foto desfocada), **até 10 s** (`SHORT_MAX_SECONDS`): fala produto + categoria + "visita o link do site que está no canal e busca o código do produto: um, zero, zero, sete!" (com código: até 15 s, voz normal; sem código: "entra no canal e clica no link", até 10 s) (acelera a voz e encurta o nome falado se passar de 10 s), corte seco a cada ~1,25 s (`shot_count`), zoom alternado, nome no 1º corte e "LINK NA DESCRIÇÃO" nos 2 últimos; upload `upload_youtube.py --short` logo após o vídeo principal. Descrição: link de afiliado na 1ª linha, vídeo completo (link clicável) na 2ª. Marcador próprio `short-AAAA-MM-DD-slot-NN-…` nos horários com horizontal; nos horários só de Short o Short usa o marcador do horário (`AAAA-MM-DD-slot-NN-…`) e a 2ª linha da descrição aponta para a lista de vídeos do canal. "Vídeo relacionado" não existe na API → não configurado |
| Facebook (página) | `upload_facebook.py`, depois dos uploads do YouTube (`continue-on-error`, nunca derruba o YouTube). Secrets `FACEBOOK_PAGE_ID`, `FACEBOOK_PAGE_TOKEN`. Se o secret tiver token de **usuário** (ex.: o mesmo do Instagram), `page_token()` troca pelo token da página (`/{page_id}?fields=access_token`); dry-run mostra `FACEBOOK_TOKEN_CHECK` (tipo, validade, escopos — nunca o valor). posta nos horários com horizontal do dia (3–5/dia; `FACEBOOK_SLOTS` fixa outros). Vídeo vertical próprio (`build_facebook_package`): fala e mostra "clique no link da descrição". Descrição com **link de rastreio** (`generateShortLink` com sub_ids `facebook`/`dAAAAMMDD`/`sNN`, relatório de conversões da Shopee); YouTube segue com o link de sempre. Marcador `facebook-AAAA-MM-DD-slot-NN-…` (teste: `test-facebook-…`). Teste real: input `facebook_test=true` com `dry_run=true` (publica só no Facebook) |
| Instagram (Reels) | `upload_instagram.py`, depois do Facebook (`continue-on-error`). Conta profissional vinculada à página; token `INSTAGRAM_ACCESS_TOKEN` (ou `FACEBOOK_PAGE_TOKEN` com instagram_basic + instagram_content_publish), conta `INSTAGRAM_ACCOUNT_ID` ou descoberta pela página. Upload resumable (arquivo direto, sem URL pública). Mesmos horários do Facebook (`INSTAGRAM_SLOTS` fixa outros). Vídeo próprio (`build_instagram_package`): fala e mostra o **código do produto** ("visita o site pelo link na bio e digita o código: quatro, oito, dois, um!", por extenso — algarismos a voz lia errado), sem código → "link na bio". Legenda com SEO (`build_instagram_caption`): 1ª linha "Produto da Shopee: achadinho de categoria", 2ª "toque em @perfil e clique no link da biografia" (@ preenchido na publicação), código, "Buscas:" do autocomplete, até 5 hashtags. Depois do Reels publica o mesmo vídeo nos **Stories** (`INSTAGRAM_STORIES=0` desliga; falha nunca desfaz o Reels). Marcadores `instagram-…` e `instagram-story-…`. Em dry-run só valida vídeo + conta + mostra a legenda; teste real: input `instagram_test=true` com `dry_run=true` |
| Instagram extra (~30 itens/dia no total) | `instagram_extra.py` + `instagram-extra.yml`, disparado pelo heartbeat (`instagram_extra.py due` a cada 5 min). `INSTAGRAM_EXTRA_PER_DAY` (var, padrão 22; 0 desliga) itens de 07:15 a 23:15 no rodízio story, carrossel, story, imagem, story, reels (+ os Reels/Stories dos horários do YouTube ≈ 30). Cada item = produto novo da API (não repete no mês); carrossel = 5 produtos da mesma categoria, 1 por slide. Artes `instagram_cards.py` (laranja, foto oficial, "CÓDIGO N", "link na bio"; nunca preço). Imagens: a API só aceita URL → foto **não publicada** da página do Facebook (CDN da Meta), apagada depois. Atraso > 75 min: item pulado (sem rajada). Reels extras saem como **Reels de teste** do Instagram (`trial_params` SS_PERFORMANCE, Graph API v23.0: primeiro só para não seguidores, o Instagram compartilha com os seguidores se for bem); os Reels dos horários do YouTube seguem normais, então no dia eles se intercalam. Recusado → publica como Reels normal (`INSTAGRAM_TRIAL_FALLBACK`); var `INSTAGRAM_TRIAL_REELS=0` desliga. Marcador `instagram-extra-AAAA-MM-DD-NN-<formato>-item-ID.json` ("item", não "product", para não mexer no rodízio do YouTube). Teste: `instagram-extra.yml` com `dry_run=true` (e `kind`) |
| Comenta QUERO → link no privado | `comment_dm.py` (heartbeat a cada 15 min): posts das últimas 48 h com comentário "QUERO"/"LINK" sem resposta da conta → resposta privada (Private Replies API: direct no Instagram, Messenger no Facebook) + resposta pública "Te mandei no direct! 📩" (marca como atendido; sem estado). Link: Instagram = `/codigo/N` do código da legenda (carrossel = todos); Facebook = link de rastreio da descrição. **Desligado** até `comment_dm_config.json` `enabled=true`; ligado, Reels/Facebook/legendas trocam a chamada para "Comenta QUERO que eu te mando o link no direct/Messenger" (YouTube não muda). Precisa de instagram_manage_comments, instagram_manage_messages, pages_read_user_content, pages_manage_engagement, pages_messaging (acesso avançado/App Review para responder ao público). `comment_dm.py check` (roda no dry-run do `instagram-extra.yml`) mostra o que falta |
| Código do produto (site principal) | `product_code.py`: `POST https://achadinhosnainternet.online/api/youtube-products {"automation_token": SEO_AGENT_TOKEN, "slot", "product"}` (app Lovable "AFILIADO SHOPEE", página `/codigo/<n>`). Usa o código devolvido para o nosso produto; sem token/código o vídeo sai sem código (nunca falha). Código na tela dos 2 últimos cortes do Short/Facebook ("CÓDIGO 4821") e na 3ª linha das descrições (link de afiliado continua na 1ª) |
| Upload | `upload_youtube.py` (idempotência por horário: `YOUTUBE_SKIP_SLOT_ALREADY_PUBLISHED`) |
| Playlists por categoria | `affiliate/playlists.py` + `seo/playlist_backfill.py` (job analyze do `posting-analysis.yml`): coloca até 30 vídeos públicos/dia (novos e antigos) em "Achadinhos Shopee: <Categoria>" **só na janela 02:00–04:59 de Brasília** (cota que sobrou do dia; renova à meia-noite do Pacífico) e para no 1º "cota excedida". **Nunca no upload**: em 12/12 as playlists no upload esgotaram a cota e derrubaram os horários 9 e 10. Precisa do escopo `youtube.force-ssl`; sem ele só avisa (`YOUTUBE_PLAYLIST_SKIPPED`). Legendas automáticas: não enviamos (captions.insert = 400 unidades/vídeo; o YouTube já gera pt-BR) |
| Agenda | `.github/workflows/youtube-shopee.yml` (crons por horário, aceita até 60 min de atraso) |
| Monitor | `shopee-publication-watchdog.yml` + `video-automation/monitor/channel.json` (recupera até 240 min, máx. 3 tentativas) |
| SEO contínuo | `seo-review.yml` → `video-automation/seo/learnings-shopee.json` |
| Vitrine Google (GitHub Pages) | job `site` em `posting-analysis.yml` → `video-automation/site/build_site.py`: página por produto (vídeo incorporado, texto, link `rel=sponsored`, JSON-LD `VideoObject` + breadcrumb), páginas por categoria, `sitemap.xml` com extensão de vídeo, `robots.txt`, IndexNow (Bing). Dados: campo `site` dos marcadores do ledger; páginas antigas sem esse campo pegam link de afiliado/texto/categoria da descrição do vídeo no YouTube (`enrich_from_youtube`). Link de afiliado visível na página. URL: https://marketingdigitalmkt24-code.github.io/youtube-shopee-automacao/ — com domínio próprio em Settings → Pages (achadinhosnainternet.online) o github.io redireciona e `resolve_site_url()`/`live_site_url()` passam a usar o domínio sozinhos (entra na descrição do YouTube só quando está no ar). Search Console: var `GOOGLE_SITE_VERIFICATION` |

### Conteúdo para alcance (Shorts, Reels, Facebook)
- **Gancho nos 2 primeiros segundos** (`shorts.SHORT_HOOKS`): fala + texto do 1º corte ("VOCÊ CONHECIA ESSE?"), nome do
  produto no 2º corte. Mesmo gancho do produto em todas as redes; A/B por `choose_short_hook` (rodízio → melhor em 3 de 4
  quando houver ≥ 3 vídeos por gancho). Medido pelo **título do Short** ("Você conhecia? X da Shopee #shorts") em
  `short_hook_scores` do `learnings-shopee.json` (`seo_performance_review.py`). Sem promessa sobre o produto.
- **Pergunta genuína** para comentários nas descrições/legendas ("Você já conhecia? Conta aqui nos comentários!";
  carrossel: "Qual dos 5 você escolheria?"). Nunca "comenta SIM"/"marque um amigo" (o Facebook rebaixa como isca).
- Carrossel com **capa** "N ACHADINHOS DE <CATEGORIA> NA SHOPEE" + grade das fotos oficiais + "ARRASTA PARA O LADO".

### Estilo da thumbnail (exclusivo deste canal)
Laranja Shopee com raios e pontos, selo amarelo "ACHADINHO SHOPEE!", **foto oficial do produto** como destaque
(cartão branco inclinado + segunda foto), nome curto do produto em Anton (sem medidas/"opções na descrição"),
categoria e "LINK NA DESCRIÇÃO". **Nunca desenhar preço nem promessa** (preço muda). Não reaproveitar o estilo roxo do Instagram nem o verde do VivaLeve.

### SEO deste canal
Título: produto + "da Shopee" + gancho A/B + `| categoria`. Descrição: link de afiliado na 1ª linha, palavra-chave na 2ª,
"PERGUNTAS FREQUENTES" (onde comprar / vale a pena / preço → sempre "confira no anúncio"), "Buscas relacionadas" do
autocomplete, link repetido no fim, até 4 hashtags. Tags do autocomplete filtradas. Sem afirmações que o anúncio não comprove.

### Regras que não podem quebrar
1. Um vídeo por data+horário (nunca checar duplicidade só por produto).
2. Só imagens/vídeos oficiais do anúncio do produto; nada de imagem de outro produto.
3. Fontes em `affiliate/fonts/` são OFL — manter as licenças.

## Como testar (nunca publicar em teste)
- `cd video-automation/tests && python -m unittest test_shopee_youtube_automation test_upload_idempotency test_youtube_seo_skill`
- Workflow sem enviar ao YouTube: `gh workflow run youtube-shopee.yml --ref <branch> -f slot=11 -f dry_run=true -f publish_public=false -f date=<AAAA-MM-DD>`
  (atenção: `publish_public=false` **sem** `dry_run=true` faz upload privado).

## Fluxo de trabalho
Branch → commit → dry-run → PR → merge squash no `main`. Outras sessões commitam aqui (heartbeat/watchdog): `git fetch` + rebase antes do PR.

## O que ainda dá para trazer do canal Instagram
- Cron de recuperação a cada 30 min com `next_due_slot.py` (hoje a recuperação depende do watchdog).
