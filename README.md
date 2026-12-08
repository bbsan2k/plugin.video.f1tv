# F1 TV Kodi Plugin

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

Este projeto é um complemento não oficial para assistir ao conteúdo do F1 TV no Kodi.
O plugin utiliza a API atual do F1 TV para listar páginas, temporadas, eventos,
conteúdos sob demanda e resultados de busca, além de iniciar a reprodução por HLS
ou DASH.

> Este projeto não é desenvolvido, autorizado ou mantido pela Formula 1.

## Autor

- [jimmiepsj](https://github.com/jimmiepsj)

## Compatibilidade

- Kodi 21 Omega
- Python 3
- `inputstream.adaptive`
- `script.module.requests`
- `script.module.pyjwt`

A declaração de dependências está em [`addon.xml`](addon.xml).

## Funcionalidades

- Página inicial baseada nos menus e páginas do F1 TV
- Navegação por temporadas, eventos, sessões e conjuntos de conteúdo
- Busca de vídeos e páginas
- Busca na F1 TV integrada à navegação inicial e localizada conforme o idioma do Kodi
- Seções equivalentes em inglês e português são consolidadas; a pesquisa de satisfação da F1 TV não aparece como conteúdo
- Etapas da temporada atual exibidas diretamente, sem a seção duplicada "Post-Race"
- Arquivo de temporadas e páginas do menu atual
- Reprodução HLS
- Reprodução DASH/MPD com Widevine
- Renovação automática de sessão
- Login direto com e-mail e senha dentro do Kodi
- Cache HTTP de respostas da API
- Retentativa única após resposta HTTP 401
- Logs do Kodi e notificações de erros

## Instalação

### Instalação pelo repositório Kodi

O add-on é publicado por um repositório Kodi hospedado no GitHub Pages. A
instalação do repositório é necessária apenas uma vez; depois, o Kodi instala e
atualiza o F1 TV Plugin diretamente.

1. Habilite **Fontes desconhecidas** em **Configurações > Sistema > Add-ons**.
2. No Kodi, abra **Configurações > Gerenciador de arquivos > Adicionar fonte**.
3. Informe `https://jimmiepsj.github.io/plugin.video.f1tv/` como endereço e dê
   um nome, por exemplo, `jimmiepsj`.
4. Escolha **Add-ons > Instalar a partir de um arquivo ZIP > jimmiepsj** e
   selecione `repository.jimmiepsj-1.0.0.zip`.
5. Escolha **Instalar a partir do repositório > jimmiepsj Kodi Repository >
   Complementos de vídeo > F1TV Kodi Plugin > Instalar**.

Para instalações futuras, abra **Meus add-ons > Add-ons de vídeo > F1TV Kodi
Plugin > Versões** ou deixe as atualizações automáticas do Kodi habilitadas.
Não é necessário desinstalar o complemento nem reiniciar o Kodi para uma
atualização normal.

Se a fonte não exibir os arquivos, a publicação inicial do GitHub Pages ainda
não foi concluída. Consulte a execução **Publish Kodi
repository** na aba **Actions** do GitHub e as instruções de configuração em
[`publish-kodi-repository.yml`](.github/workflows/publish-kodi-repository.yml).
O workflow tenta habilitar o Pages automaticamente. Se o GitHub negar essa
permissão, configure **Settings > Pages > Build and deployment > Source: GitHub
Actions** uma vez e reexecute o workflow.

### Publicação de atualizações

O workflow gera o ZIP versionado do add-on, o índice `addons.xml` e seu MD5, e
publica os arquivos no GitHub Pages ao enviar alterações para `main` ou
`develop`. Antes de publicar uma nova versão do plugin, aumente o atributo
`version` em [`addon.xml`](addon.xml); Kodi só reconhece uma atualização quando
o número da versão é maior que o instalado.

## Login e sessão

Na primeira execução, o complemento solicita o e-mail e a senha diretamente no
Kodi e salva os valores nas configurações. Não é necessário abrir um navegador,
escanevar QR Code ou copiar uma URL de callback.

O complemento inicia o OAuth da conta em Python, extrai o fluxo DaVinci observado
pela F1 TV e envia e-mail e senha diretamente para a API de autenticação.
Depois troca o código OAuth por tokens, solicita o subscription token, obtém o
entitlement e salva a sessão no perfil como `f1tv_session.json`.

Na próxima execução, o complemento primeiro tenta usar o refresh token ou a
sessão local ainda válida. Quando uma credencial expira ou recebe HTTP 401, ele
tenta renovar a sessão e, se necessário, executa novamente o login direto com o
e-mail e a senha já armazenados.

### Refresh token inicial

Um refresh token pode ser informado em **Configurações do complemento**. Ele
também pode ser colocado no perfil do complemento em `f1tv_session.json`:

```json
{
  "refresh_token": "..."
}
```

Após uma atualização bem-sucedida, o complemento mantém no perfil o access token,
o refresh token recebido e o horário de expiração. Tokens, refresh tokens,
entitlements e cabeçalhos de autorização não devem ser enviados aos logs,
compartilhados ou adicionados ao repositório.

Se uma API retornar HTTP 401, o complemento tenta atualizar a sessão uma vez e
reexecuta a requisição. Repetições consecutivas são evitadas.

## Configurações

As opções disponíveis no complemento são:

- **Debug**: ativa a saída de depuração
- **Username** e **Password**: e-mail e senha usados pelo login direto
- **Widevine license API key**: chave opcional enviada ao endpoint de licença
- **Widevine license URL**: endpoint usado pelo DRM Widevine
- **Initial F1 TV refresh token**: refresh token opcional usado para iniciar ou
  renovar a sessão

Por padrão, a URL de licença é
`https://v3.license.tiled.media/renew`.

## Reprodução

A reprodução moderna tenta primeiro obter um manifesto DASH/MPD. Se o catálogo
não fornecer esse manifesto, o complemento consulta o endpoint HLS e usa o
manifesto devolvido.

Para DASH, o complemento usa o `inputstream.adaptive` com:

- `manifest_type=mpd`
- Widevine
- URL e chave de licença configuráveis
- token de entitlement em cabeçalho da requisição

Para HLS, o complemento usa o mesmo adaptador com
`manifest_type=hls`.

## Desenvolvimento

### Estrutura

- `main.py`: ponto de entrada mínimo do complemento
- `resources/lib/plugin.py`: rotas, menus, itens de lista e reprodução
- `resources/lib/F1TVParser/F1TV_Minimal_API.py`: endpoints e respostas da API
- `resources/lib/F1TVParser/AccountManager.py`: login direto, OAuth, tokens e entitlement
- `resources/lib/kodicache.py`: cache HTTP e armazenamento de tokens
- `resources/settings.xml`: opções exibidas no Kodi
- `tests/`: testes unitários com stubs de APIs do Kodi

### Instalar ferramentas de desenvolvimento

```bash
python -m pip install pytest
```

O projeto usa `pytest` nos testes e não há dependências Python específicas
de gestão externa além das dependências do add-on no Kodi.

### Executar os testes

```bash
py.test -v
```

Os testes cobrem a navegação moderna, construção de URLs, extração de
manifests, resposta a erros HTTP, renovação de sessão, login direto,
persistência de tokens e validação de entitlement.

Como os módulos `xbmc` não existem fora do Kodi, os testes fornecem módulos
stub em `tests/test_modern_api.py`.

## Cache e privacidade

As respostas da API são armazenadas no diretório `cache` do perfil do Kodi por
até cinco minutos. Requisições posteriores podem enviar `If-None-Match` ou
`If-Modified-Since` quando os cabeçalhos estiverem disponíveis.

A sessão fica em `f1tv_session.json`, no perfil do complemento. Cookies de sessão,
tokens de longa duração e dados de entitlement são tratados como credenciais.
Não habilite logs para imprimir esses dados e não publique arquivos do perfil.

## Limitações

- A disponibilidade e o formato dos endpoints do F1 TV podem mudar sem aviso.
- O acesso depende de uma assinatura válida e das permissões da conta.
- Algumas regiões ou dispositivos podem não suportar a reprodução Widevine.
- O complemento não foi projetado para contornar restrições geográficas ou
  tecnológicas da plataforma.

## Reportar problemas

Ao abrir uma issue, informe:

1. Versão do Kodi
2. Sistema operacional e arquitetura
3. Versão do complemento
4. Mensagem exibida ou trecho relevante dos logs
5. Etapas para reproduzir o problema

Não inclua usuário, senha, access token, refresh token, entitlement, autorização
completa ou conteúdo de `f1tv_session.json` nos logs ou issues.

## Licença

Licenciado sob a [MIT License](LICENSE).

F1, F1 TV e as marcas relacionadas pertencem aos seus respectivos titulares.
