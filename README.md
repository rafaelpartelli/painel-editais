# Painel de Editais de Saúde

Painel estático para clientes pesquisarem licitações abertas por estado e município, com dados da API de Consulta do PNCP. Sem servidor e sem banco: um robô grava arquivos JSON e a página os lê.

## Como funciona

O robô (`robo/coletar_editais.py`) roda em três fases, cada uma isolada: se uma falhar, as outras seguem e o erro vai para `dados/meta.json`.

1. **Fase 1, itens e documentos** (`robo/fase1_itens.py`): para cada edital, busca itens, documentos (link do edital em PDF) e histórico de alterações na API de integração do PNCP. Os itens reclassificam o tema (um objeto genérico, como "registro de preços", é promovido quando os itens são de saúde). Grava `dados/det/<UF>.json`, lido só quando alguém abre o detalhe. Orçamento por execução em `enriquecimento` (`max_chamadas`, `tempo_max_min`): o conteúdo completo se forma em alguns dias.
2. **Fase 2, coleta incremental** (`robo/fase2_incremental.py`): em modo `auto`, faz coleta completa a cada 7 dias e, nos demais, busca só o que mudou desde o último ponto (`contratacoes/atualizacao`). Remove revogados, anulados e cancelados, e mantém os suspensos marcados (a página os oculta por padrão). O ponto de partida fica em `dados/estado.json`.
3. **Fase 3, inteligência de mercado** (`robo/fase3_inteligencia.py`): contratos vigentes de saúde (`dados/contratos/`), preços unitários homologados por item (`dados/precos/`) e itens previstos nos planos de contratações anuais (`dados/pca/`). Contratos com pessoa física têm o nome suprimido.

A página (`index.html`, `js/`, `css/`) lê esses arquivos e desenha o mapa do Brasil e o de cada estado (`mapas/`). Se uma UF falhar, o robô mantém o arquivo anterior dela e registra o erro.

Uso na linha de comando: `--modo auto|completo|incremental` e `--fases 1,2,3` (por exemplo, `--fases 1,2` para pular a fase 3).

## Publicar

**Opção A, GitHub + Hostinger (recomendada).**
1. Crie o repositório e envie esta pasta.
2. Em *Actions*, rode "Coletar editais do PNCP" uma vez (`Run workflow`) e confira se `dados/` foi preenchido. Depois ele roda sozinho todos os dias à noite (20:32 em Brasília), com reforços às 22:32 e 23:32 que só rodam se a coleta do dia ainda não tiver terminado com sucesso.
3. Na Hostinger (hPanel), conecte o repositório em *Git* e ative a implantação automática para a pasta do site com pasta de instalação `editais`, para abrir em `partelli.pro/editais`. Cada coleta gera um commit e a Hostinger publica sozinha.

**Opção B, robô no seu computador.** Se o PNCP recusar as conexões do GitHub (mesmo padrão dos robôs do DOU e do InvestSUS), agende `robo/rodar_local.sh` no cron da máquina Server. O restante do fluxo é igual.

## Testar sem rede

```
python3 tests/mock_pncp.py 8765 &
python3 robo/coletar_editais.py --base-url http://127.0.0.1:8765/api/consulta/v1 --saida /tmp/dados_demo
```
Dados gerados com `--base-url` diferente do PNCP recebem `demo: true` e a página exibe a faixa "DADOS DE DEMONSTRAÇÃO". Nunca publique essa saída.

## Filtros, região e empresa (CNPJ)

- **Região e estado:** os seletores e o mapa filtram a lista, os totais, o ranking e o mapa. Escolher um estado limpa a região.
- **Mapa da busca:** com qualquer filtro ativo e os dados carregados, o mapa passa a colorir só o que passa pelos filtros.
- **Empresa:** ao digitar um CNPJ válido (14 caracteres), a consulta dispara sozinha (`js/cnpj.js`: BrasilAPI, com CNPJ.ws como reserva). As atividades principal e secundárias (CNAE) aparecem em uma lista com caixa de marcação; cada uma liga temas de edital pela tabela de `js/cnae.js` (subclasse, classe e divisão). Os editais são filtrados pelos temas das atividades marcadas e pelo estado da empresa, ordenados por aderência (principal pesa mais que secundária) e cada cartão mostra qual atividade casou. A tabela de CNAE é inicial e deve ser revisada com empresas reais. O CNPJ não é guardado nem vai para a URL.
- **Abas:** Editais abertos, Contratos vigentes, Preços de referência e Planejamento (PCA). Respeitam território, tema e busca.
- **Detalhe do edital:** itens com preço de referência (mediana de compras homologadas), documentos e histórico de alterações.
- **Trocar a fonte do CNPJ:** reescreva `buscarEmpresa()` em `js/cnpj.js` (por exemplo, para ler uma base da Receita pré-processada pelo robô). O restante do painel não muda.
- **Aviso de LGPD:** o número digitado é enviado do navegador do usuário ao serviço de consulta. O texto da página informa isso.

## Ajustes comuns

- Todas as áreas (não só saúde): `"escopo": "todos"` em `robo/config.json`.
- Palavras-chave e temas: `robo/config.json`.
- Regenerar mapas: `scripts/gerar_mapas.py` (malha municipal do IBGE, via tbrugz/geodata-br, simplificada com mapshaper).

## Pontos a validar na primeira coleta real

Construído a partir da documentação pública (OpenAPI do PNCP) e testado só contra um servidor de simulação. Na primeira execução real, confira em `dados/meta.json` (`fase1`, `fase3`, `avisos`):
- tamanho máximo de página e limite de requisições da API (o robô trata HTTP 429 com espera);
- se a consulta sem `codigoModalidadeContratacao` é aceita (há plano B que percorre as 13 modalidades);
- nomes exatos dos campos de retorno (o robô usa `.get` e não quebra se algum faltar);
- tempo de resposta da API de integração (itens, arquivos, resultados), que define quantos dias o enriquecimento leva para cobrir todos os editais;
- volume de `dados/` no repositório (det, precos e contratos crescem; `retencao_dias` em `precos` limita).

## Privacidade e limites

Sem cookies, sem rastreador e sem coleta de dados pessoais. Os dados dos editais são públicos e de responsabilidade dos órgãos. O painel não substitui a leitura do edital oficial.
