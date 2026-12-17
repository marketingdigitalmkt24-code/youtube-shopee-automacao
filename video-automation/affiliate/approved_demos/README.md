# Demonstrações de fornecedores

Use international.json para cadastrar clipes revisados. A chave é o item_id do anúncio brasileiro. Confirme manualmente que o vídeo mostra a mesma variante, não inclui preços ou links estrangeiros, não traz alegações incompatíveis e permite corte, dublagem e publicação comercial no Brasil em todas as redes indicadas. Não cadastrar mídias com obrigações de atribuição sem implementar os créditos.

Exemplo fictício de formato

```json
{
  "123456789": {
    "shop_id": "1234",
    "model": "Modelo XYZ",
    "url": "https://example.org/demo.mp4",
    "sha256": "substituir pelo SHA-256 hexadecimal do arquivo revisado",
    "start_seconds": 0,
    "rights_reference": "referência pública da licença ou identificador interno",
    "cleared_for_edits_and_ads_br": true,
    "networks": ["instagram", "facebook", "youtube"],
    "expires": "2027-12-31"
  }
}
```

Use um link HTTPS público direto, sem redirecionamento ou parâmetros privados. Nunca grave credenciais nem contratos no repositório público. Omita expires apenas para autorização sem prazo. O nome do modelo precisa aparecer no título da oferta. Se o arquivo mudar, revise o vídeo e atualize o hash. O cadastro não autoriza outros produtos da loja.
