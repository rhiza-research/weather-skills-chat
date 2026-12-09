# Tracing

Weather Skills Chat can send a trace of every chat to Langfuse, so admins can see what the model was asked, which tools it ran, what they returned, and how many tokens each step used. A tracing problem never stops a chat.

## What a trace shows

Each chat request, from a user or from a [[Scheduled Tasks]] run, becomes one trace. The trace is tagged with the user, the chat, the chat's organization by identifier and name, the model, the tools offered, and whether it came from a chat or a scheduled task. Its tool runs and model calls, including those OpenRouter records, carry the same organization, so a failure caused by an organization's settings shows which organization to fix. Inside it are:

- Each model call, with the messages sent, the tools offered, the model's reply, and token usage. When a connection hands its model calls to OpenRouter, OpenRouter's record of each call appears here in place of the app's. See below.
- Each cache keep-alive call described on [[Deployment]], named `cache-keepalive`, on a connection set to OpenRouter Broadcast. On other connections they are not traced.
- Each tool run, with its input and output. A skill's tool run carries the skill's version in Langfuse's version field. A tool run on the tool runner also shows its CPU time, the peak memory of its largest process, and how long the skill itself ran.

Very long inputs and outputs are shortened.

The trace, its tool runs, and its model calls, including those OpenRouter records, carry the deployed release in Langfuse's release field: the value of `WEBUI_IMAGE_TAG` on [[Deployment]]. When it is empty, the app sets no release.

Traces sent to Langfuse include the user's email address, and the contents of the chat's messages, tool inputs, and tool outputs.

## Model calls recorded by OpenRouter

Each OpenAI-compatible connection in the admin settings has a Model-call tracing setting.

- App, the default, has the app record the connection's model calls in the trace.
- OpenRouter Broadcast hands recording to OpenRouter. The app records no model call for the connection, and sends OpenRouter what it needs to place its own record inside the chat's trace. OpenRouter's record shows the model that answered and the cost OpenRouter charged. When the app cannot send a call, or OpenRouter answers with an error, the app records that failure in the trace.

The generation names and `prompt_parts` below reach Langfuse only through OpenRouter Broadcast. OpenRouter's record of a chat reply is named `llm`, and a background task's call, such as titling a chat, is named after its task. A cache keep-alive call is named `cache-keepalive`, and the call that compacts a long chat is named `chat-compaction`. Each record's metadata also carries `prompt_parts`: how many characters of the request were the system prompt, each tool's definition, each tool's results, and the rest of the conversation, and, under `attachments`, how many non-text blocks such as images and files it carried.

While tracing is on, the app sends OpenRouter the user's email address, the chat's identifier, its organization's identifier and name, and the `prompt_parts` above (the names of the tools in the request, the character count of each part, and the number of non-text blocks) with every model call on a connection set to OpenRouter Broadcast. While tracing is off, it sends none of them.

OpenRouter Broadcast records calls only when Broadcast to the same Langfuse project is set up in OpenRouter:

1. In Langfuse, create an API key pair for the project.
2. In OpenRouter, turn on Broadcast in the observability settings, add Langfuse as a destination with that key pair, and test the connection.
3. Limit the Langfuse destination to the OpenRouter API keys the connection uses. OpenRouter records every request made with a key Broadcast covers, so every connection that uses those keys must be set to OpenRouter Broadcast, or its calls are recorded twice.
4. In the admin settings, edit the connection and set Model-call tracing to OpenRouter Broadcast.

A deployment can set Model-call tracing in the environment instead, with `OPENAI_API_CONFIGS` on [[Deployment]]: `{"0": {"model_call_tracing": "openrouter"}}` sets connection `0` to OpenRouter Broadcast.

## Settings

| Env var | Default | Effect |
|-|-|-|
| `LANGFUSE_PUBLIC_KEY` | empty | Langfuse public key |
| `LANGFUSE_SECRET_KEY` | empty | Langfuse secret key |
| `LANGFUSE_BASE_URL` | not set | Address of the Langfuse server |
| `LANGFUSE_HOST` | not set | Address of the Langfuse server, used when `LANGFUSE_BASE_URL` is not set |
| `LANGFUSE_ENABLED` | not set | Turns tracing on or off |
| `LANGFUSE_TRACING_ENABLED` | not set | Turns tracing on or off when `LANGFUSE_ENABLED` is not set |
| `LANGFUSE_TRACING_ENVIRONMENT` | `default` | The Langfuse environment traces are filed under, including the model calls OpenRouter records |

When neither address is set, traces go to Langfuse Cloud at `https://cloud.langfuse.com`.

Tracing needs both keys. With both keys set and no on or off switch, tracing is on. When a switch is set, tracing is on only if it is `true`.

The Helm chart always sets `LANGFUSE_ENABLED`, so in a chart deployment tracing is on only when the chart turns it on. See [[Deployment]].
