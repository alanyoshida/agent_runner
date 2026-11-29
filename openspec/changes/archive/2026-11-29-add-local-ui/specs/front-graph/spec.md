# Spec Delta

## ADDED Requirements

### Requirement: Sessões dos agentes identificáveis
O estado da frente SHALL identificar a sessão do agente de cada papel: a sessão do Dev e a sessão do Revisor de cada volta de revisão, inclusive das voltas refeitas depois de uma falha. Isso MUST permitir mostrar a conversa de qualquer agente da frente a qualquer momento.

#### Scenario: Três voltas de revisão
- **WHEN** a frente passa por três voltas de revisão
- **THEN** o estado da frente lista três sessões do Revisor, cada uma com o número da volta

### Requirement: Transcrição das sessões preservada
Antes de remover o sandbox no fim da frente, o sistema SHALL gravar na pasta da execução a transcrição completa de cada sessão de agente da frente: mensagens, partes de texto, chamadas de ferramenta e perguntas. A falha em gravar uma transcrição MUST ser registrada no relatório, e a frente continua encerrando.

#### Scenario: Frente pronta para integrar
- **WHEN** a frente termina em "pronta para integrar"
- **THEN** a pasta da execução contém a transcrição da sessão do Dev e de cada sessão do Revisor
- **AND** o sandbox é removido depois disso

#### Scenario: Sandbox perdido antes do fim
- **WHEN** a frente termina e o sandbox já não existe
- **THEN** o relatório registra que as transcrições não puderam ser gravadas
- **AND** a frente termina normalmente
