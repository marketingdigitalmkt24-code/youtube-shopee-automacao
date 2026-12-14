# CHECKPOINT — Achadinhos Shopee (youtube-shopee-automacao)

Ler junto com o `CLAUDE.md` no início de cada sessão. Atualizar ao fim de cada tarefa.
Última atualização: 2026-12-14.

## Objetivo
Crescimento orgânico (prioridade: quem ainda não é inscrito/seguidor) → clique no link de afiliado/site → venda.
Marca: "Achadinhos Shopee" — YouTube `UC3LvNIrhBVC-BLrbQFjNjfA`, página do Facebook, Instagram profissional,
site `achadinhosnainternet.online` (código do produto `/codigo/N`) e vitrine no GitHub Pages.

## Estado atual (o que já roda sozinho no GitHub Actions)
- Agenda variável 5–10 horários/dia (experimento de quantidade, `posting-experiment.json`); Short em todo horário ativo,
  horizontal em 1 de cada 2. Facebook + Instagram (Reels + Stories) nos horários com horizontal; Instagram extra ~22 itens/dia.
- Escolha de produto: radar viral (Shorts BR do nicho) → Google Trends → mais vendidos / novos; pontuação por vendas,
  avaliação, comissão e (desde 2026-12-14) **peso do aprendizado do próprio canal** (`learning_boost`, ±4 pontos).
- Ganchos A/B (título e 2 primeiros segundos do Short), SEO do autocomplete, thumbnail laranja, código do produto.
- Relatórios: `seo/RELATORIO-SEO-shopee.md` (semanal) e `seo/RELATORIO-QUANTIDADE-shopee.md` (diário).
- Monitor/watchdog recupera horários perdidos; idempotência por data+horário.

## Métricas reais disponíveis (YouTube Analytics, 2026-11-16 a 2026-12-13)
- Origem das views: Feed do Shorts 78,8%, Busca 18,8%, Sugeridos 1,0%, Inscritos 1,0% → quase todo o alcance já é
  descoberta (não inscritos). Média ~370 views/dia nos dias de 10 Shorts; ~0–1 inscrito/dia.
- Mediana do vídeo: 0,66 views/dia (relatório de 2026-12-11). Títulos longos > curtos; gancho "achadinho da Shopee" lidera.
- Não temos ainda: retenção/CTR por vídeo, alcance de não seguidores no Instagram/Facebook, cliques/conversões da Shopee.

## Alterações desta sessão (2026-12-14)
| Mudança | Arquivos |
|---|---|
| Detecção de vídeos fora da curva (≥ 2x a mediana de views/dia, piso 1/dia) com categoria, formato e gancho | `seo/seo_performance_review.py` |
| Desempenho por categoria (`category_scores`, peso conservador) no `learnings` e no relatório | `seo/seo_performance_review.py` |
| Público novo: views/minutos de não inscritos x inscritos (`subscribedStatus`), metas internas 70/80/90% | `seo/posting_analysis.py` |
| Escolha do produto usa os termos que já trouxeram audiência (`learning_boost`; `SHOPEE_LEARNING_BOOST=0` desliga) | `affiliate/fetch_shopee_products.py` |
| Testes | `tests/test_growth_learning.py` (suíte completa: 176 testes OK) |

## Decisões
- CTA = "visita o site e digita o código" (decisão do usuário, 2026-12-14); "Comenta QUERO" fica desligado.
- Peso do aprendizado limitado a ±4 (vendas/avaliação valem ~30–40) para não matar a exploração de temas novos.
- Metas de público novo são referência interna, nunca promessa.

## Pendências / próximas tarefas
1. Conferir no próximo `posting-analysis` se a seção "Público novo" aparece (se faltar, o log mostra
   `YOUTUBE_ANALYTICS_AUDIENCE_SKIPPED`).
2. Conferir no próximo `seo-review` as seções "Vídeos fora da curva" e "Desempenho por categoria".
3. Retenção por vídeo (`audienceWatchRatio` / `averageViewPercentage` por vídeo no Analytics) para medir ganchos
   pela retenção e não só por views/dia.
4. Insights do Instagram/Facebook (alcance de não seguidores, compartilhamentos, salvamentos): precisa do escopo
   `instagram_manage_insights` / `read_insights` no token da Meta — **depende do usuário**.
5. Conversões: relatório de conversões da Shopee por sub_id (já marcamos Facebook com sub_ids) — falta ler a API.
6. Cron de recuperação a cada 30 min com `next_due_slot.py` (do canal Instagram).

## Autorizações existentes
- Publicação automática nos horários do projeto (YouTube, Facebook, Instagram) já em produção.
- Fluxo: branch → testes → dry-run → PR → merge squash. Nunca publicar em teste.
