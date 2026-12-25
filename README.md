# Jarvis

Um assistente de voz em português inspirado no Jarvis do Homem de Ferro. Você fala com ele pelo computador e ele responde em voz alta, cuida da sua agenda e dá ordens a agentes de IA por você.

Feito com Python, JavaScript puro e SQLite. O Claude escreve as respostas e a ElevenLabs transforma fala em texto e texto em fala.

![Tela do Jarvis: esfera no centro, medidores do computador, agentes, agenda do dia e conversa](docs/tela.jpg)

*Tela com dados de exemplo.*

## O que ele faz

| Você diz | O que acontece |
| --- | --- |
| "Oi, Jarvis, me explica o que é um ponteiro" | Ele responde em voz alta. Se você começar a falar, ele para e escuta. |
| "Anota comprar pão" | Cria a tarefa e mostra na tela. |
| "Marca dentista amanhã às nove" | Põe na agenda e avisa dez minutos antes. |
| "Me lembra de ligar para a Paula às três" | Toca um aviso na hora. |
| "Passa a reunião para sexta" | Encontra o compromisso e muda a data. |
| "Cria um agente para estudar C comigo" | Cria um agente de IA com esse papel. |
| "Pede para o Portfólio revisar o README" | O agente trabalha em segundo plano, e o Jarvis conta quando ele termina. |

Também dá para fazer tudo digitando. A tela mostra a conversa, as tarefas, a agenda do dia, a situação dos agentes e o uso de CPU, memória e disco do computador.

## Como rodar

Precisa de Windows e Python 3.11 ou mais novo, além de contas na ElevenLabs (o plano gratuito serve para testar) e na Anthropic. Os agentes usam também o [Claude Code](https://code.claude.com/docs/en/setup).

1. Clique em **Code > Download ZIP**, extraia a pasta e abra `iniciar.bat`. Na primeira vez ele prepara o ambiente e depois abre o navegador em `http://127.0.0.1:8765`.
2. Em **Configurações de Voz**, conecte as duas chaves:
   - **ElevenLabs**: crie em <https://elevenlabs.io/app/api/api-keys>, com acesso a Text to Speech, Speech to Text e Voices (leitura). A permissão User (leitura) é opcional e serve para mostrar o plano.
   - **Claude**: crie em <https://platform.claude.com/keys/api-keys>. O uso é cobrado em créditos.
3. Escolha uma voz e clique em **Testar voz**.
4. Clique em **Falar com Jarvis**.

Sem as chaves, a tela mostra "Não conectado". O aplicativo não simula conexão.

## Como funciona

```
microfone ── áudio ──▶ ElevenLabs (scribe_v3_live) ── texto ──▶ navegador
                                                                   │
navegador ◀── texto e áudio ── servidor local ◀────────────────────┘
                                 ├─▶ Claude (resposta em streaming)
                                 └─▶ ElevenLabs (stream-input, frase por frase)
```

- **Escuta**: o navegador fala direto com a ElevenLabs usando um token de uso único. O fim de cada fala é detectado por `turn_prediction`.
- **Fala**: cada frase é enviada para síntese assim que o Claude a termina, então o áudio começa antes de o texto acabar.
- **Interrupção**: quando chega transcrição enquanto o assistente fala, o áudio para e a geração é cancelada. O histórico enviado ao Claude guarda só o trecho que você ouviu.
- **Eco**: o cancelamento de eco do navegador fica ligado. Se você usa caixas de som altas e o assistente se interromper sozinho, use fones.

### Por que não o Speech Engine

O Speech Engine da ElevenLabs junta escuta, fala e troca de turnos, e funciona com o Claude. Mas é a ElevenLabs que se conecta ao seu servidor, então ele precisa de um endereço `wss://` público. Num assistente que roda no seu computador, isso exigiria manter um túnel (como o ngrok) aberto para a internet. Ele passa a valer a pena se o projeto for hospedado; nesse caso, `app/cerebro.py` pode ser reaproveitado no `on_transcript`.

## O painel

Todos os números da tela são medidos na hora: conexões com o Claude e a ElevenLabs, CPU, memória e disco deste computador, consumo do dia e total de mensagens. No mapa do histórico, cada ponto é uma mensagem salva. A esfera acompanha a conversa: cresce com a sua voz, acelera enquanto o Jarvis pensa e pulsa quando ele fala.

## Tarefas, agenda e lembretes

Peça falando ou escrevendo: "anota comprar pão", "marca dentista amanhã às nove", "me lembra de ligar para a Paula às três", "passa a reunião para sexta", "já paguei a luz". Também dá para adicionar, editar e concluir nas abas **Tarefas** e **Agenda**.

- Compromissos com hora avisam dez minutos antes, se você não pedir outra coisa.
- Os lembretes aparecem com som na tela, que **precisa estar aberta**. Se o Jarvis estiver fechado na hora, o aviso aparece quando você abrir.
- Tudo fica em `dados.db`, neste computador. Para responder, o Claude recebe os itens em aberto. Não há ligação com o Google Agenda nem repetição automática.

## Agentes

O painel **Agentes** reúne as conversas do Claude Code deste computador e os agentes que você criar. Dê ordens falando ("pede para o portfólio revisar o README") ou abrindo o agente. Ele trabalha em segundo plano e o Jarvis avisa quando termina.

- Conversas existentes são usadas numa **cópia**: ela lembra de tudo, e a original não muda. Os arquivos da pasta são os mesmos.
- O agente lê a própria pasta e pesquisa na internet sem perguntar. Editar, rodar comandos, abrir sites ou ler outras pastas **espera a sua autorização**, com o conteúdo completo na tela. Responda pelos botões ou dizendo "autorizo" ou "não autorizo"; um "sim" solto não vale.
- Os agentes usam o [Claude Code](https://code.claude.com/docs/en/setup) instalado no computador, com o login de quem está usando. O Jarvis não vê nem guarda esse login.
- Até dois agentes trabalham ao mesmo tempo. Eles gastam o limite do seu plano, e retomar uma conversa longa gasta mais. O modelo deles é definido em `MODELO_AGENTES`.
- Se o Jarvis fechar, as ordens em andamento param.
- Para uso pessoal, as respostas do Jarvis também podem sair pelo seu plano do Claude (opção **Pelo meu plano**, nas configurações). Se for oferecer o Jarvis a outras pessoas, [as regras da Anthropic](https://code.claude.com/docs/en/legal-and-compliance) pedem o uso da API.

## Segurança e privacidade

- As chaves ficam no Gerenciador de Credenciais do Windows ou em variáveis de ambiente. A tela só recebe os quatro últimos caracteres. Uma chave só é salva depois que o serviço a aceita.
- O servidor atende só este computador e recusa pedidos vindos de outros sites.
- O microfone só liga depois da sua autorização, que pode ser retirada nas configurações.
- Este aplicativo não grava áudio. As conversas em texto ficam em `%USERPROFILE%\.assistente-de-voz\dados.db`.
- A ElevenLabs e a Anthropic recebem o que é dito e aplicam as próprias políticas de retenção. O modo sem retenção da ElevenLabs é exclusivo de planos Enterprise. Se você trocar para o `claude-opus-5-6`, ele exige retenção de 30 dias na Anthropic.
- Não há clonagem de voz. Para usar uma voz clonada que já exista na sua conta, é preciso confirmar que você tem autorização.

## Limites

Ajuste no arquivo `.env` (veja `.env.example`):

| Variável | Padrão |
| --- | --- |
| `LIMITE_CARACTERES_FALA_DIA` | 20000 |
| `LIMITE_MINUTOS_MICROFONE_DIA` | 60 |
| `LIMITE_MINUTOS_SESSAO` | 15 |
| `LIMITE_MENSAGENS_MINUTO` | 20 |

O microfone também desliga sozinho depois de dois minutos sem fala. O Jarvis usa o Claude Haiku 5.5, o modelo mais barato. Para respostas mais elaboradas, use `CLAUDE_MODEL=claude-opus-5-6`, que custa cerca de 40 vezes mais.

## Testes

```powershell
& "$env:USERPROFILE\.assistente-de-voz\venv\Scripts\python.exe" -m pip install -r requirements-dev.txt
& "$env:USERPROFILE\.assistente-de-voz\venv\Scripts\python.exe" -m pytest
```

Os testes usam servidores falsos (`testes/falsos.py`) que imitam os protocolos documentados. Eles não gastam créditos e não provam que a sua chave funciona; para isso, use **Testar voz**.

## Decisões técnicas

- **Interrupção guarda só o que foi ouvido.** A ElevenLabs informa o instante de cada letra falada. Se a resposta é cortada, o histórico enviado ao Claude vai até esse ponto; senão ele acharia que já disse algo que a pessoa não escutou.
- **Voz frase por frase.** Cada frase vira áudio assim que o Claude a termina, sem esperar o texto inteiro. Se a voz falhar, o texto continua.
- **Chaves fora do código e da página.** Elas ficam no cofre do sistema. Para o microfone, o navegador recebe um token temporário, que serve para uma única sessão.
- **Quem autoriza é a pessoa, nunca o modelo.** "Autorizo" é reconhecido por uma regra no código, sem passar pela IA, porque um modelo pode errar ou ser enganado por um texto que leu.
- **Testes com servidores falsos.** Eles imitam a ElevenLabs e a Anthropic e permitem provocar falta de créditos, conexão que cai e agente tentando escrever fora da pasta. São 104 testes.

## Arquivos

```
app/servidor.py    rotas e proteção do servidor local
app/conversa.py    conversa ao vivo: respostas, voz e interrupção
app/cerebro.py     Claude pela API
app/plano.py       Claude pelo Claude Code instalado
app/eleven.py      ElevenLabs: vozes, transcrição e fala
app/agenda.py      tarefas, compromissos e lembretes
app/agentes.py     central de agentes e autorizações
app/banco.py       SQLite: histórico, agenda e consumo
web/               tela em HTML, CSS e JavaScript, sem framework
testes/            testes com servidores falsos
```

## Limitações

- Testado só no Windows 11, com navegador baseado no Chromium.
- Os lembretes só tocam com a página aberta.
- A transcrição e o modelo podem errar. Confira o que ele anotou.

## Como foi feito

Projeto de estudo, desenvolvido com ajuda do Claude Code: eu defini o que ele deveria fazer, testei e pedi as mudanças, e o Claude Code escreveu a maior parte do código. A ideia veio do assistente do Homem de Ferro. Não tem vínculo com a Marvel, a ElevenLabs ou a Anthropic.

Licença [MIT](LICENSE).
