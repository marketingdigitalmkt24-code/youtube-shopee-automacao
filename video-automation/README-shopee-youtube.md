# YouTube — Achadinhos na Internet (Shopee)

Automação independente que consulta diretamente a API oficial Shopee Affiliate `productOfferV2` usando credenciais armazenadas em GitHub Actions Secrets, gera vídeos originais e publica no canal Achadinhos na Internet.

## Canal e agenda
- Canal: https://www.youtube.com/@Achadinhos_na_internet-k7l
- 10 horários diários de São Paulo: 08:00, 09:30, 11:00, 12:30, 14:00, 15:30, 17:00, 18:30, 20:00 e 21:30.
- Vídeos horizontais 1920x1080, narração pt-BR, legendas, thumbnail 1280x720 e metadados SEO.
- Os produtos e links são obtidos diretamente da API oficial de afiliados; o gerador não inventa ofertas nem links. As consultas alternam 10 categorias de busca.

## Configuração de Actions

Em Settings → Secrets and variables → Actions → Secrets, configure:
- `YOUTUBE_CLIENT_ID`
- `YOUTUBE_CLIENT_SECRET`
- `YOUTUBE_REFRESH_TOKEN_SHOPEE` (OAuth autorizado especificamente para o canal Achadinhos na Internet)
- `SHOPEE_APP_ID` (App ID da API oficial de afiliados Shopee)
- `SHOPEE_APP_SECRET` (App Secret da API oficial de afiliados Shopee)

Em Settings → Secrets and variables → Actions → Variables, configure:
- `SHOPEE_SITE_URL` (opcional; URL pública do site Shopee)
- `ENABLE_YOUTUBE_SHOPEE=true` somente depois de validar os secrets e o feed.

Não use o refresh token do VivaLeve ou do canal Instagram. Não coloque tokens, arquivos .env, chaves ou código do site neste repositório.

## Segurança e publicação
O workflow fica inativo enquanto `ENABLE_YOUTUBE_SHOPEE` não for `true`. A publicação verifica se o OAuth realmente tem acesso ao canal esperado e bloqueia o envio se o canal não corresponder. Um ledger de publicações evita repetir o mesmo produto no mês. O workflow usa apenas o token de OAuth dedicado ao canal Shopee.

## Execução manual
Actions → YouTube — Achadinhos Shopee → Run workflow. Para validar sem publicar, selecione `publish_public=false`. A publicação pública exige autorização explícita e credenciais válidas.
