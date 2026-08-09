# Model role separation

## Goal

Prevent image-, video-, and voice-only models from being selected as the chat
main model, while preserving their use through capability routing and canvas
nodes.

## Model contract

Add `supports_chat: bool` to the model API contract and store it in each
model's JSON config.

- Default to `true` when the property is absent, so existing configured text
  models retain their current behaviour.
- Set it to `false` for the configured Seedream image model and video-only
  models.
- A model may have both `supports_chat` and media capability flags enabled.

## Behaviour

- The chat composer lists enabled models with `supports_chat=true` only.
- The Settings modal exposes a separate "supports chat main model" checkbox.
- Canvas nodes and capability routing continue filtering on their existing
  specialist capability flags, independently of `supports_chat`.
- The messages API validates the selected model before AgentScope runs. A
  chat-disabled model returns a controlled explanation rather than calling the
  provider's chat endpoint.

## Validation

- Backend regression tests cover model serialization, the chat-disabled
  request rejection, and compatibility when legacy model config omits the new
  flag.
- Frontend type-check/build verifies the updated model field and chat selector.
