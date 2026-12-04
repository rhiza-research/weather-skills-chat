<script lang="ts">
  import { getContext } from "svelte";
  import { toast } from "svelte-sonner";
  import dayjs from "dayjs";
  import localizedFormat from "dayjs/plugin/localizedFormat";

  import {
    createAPIKey,
    deleteAPIKey,
    getAPIKeys,
    type ApiKey,
  } from "$lib/apis/auths";
  import { organizations } from "$lib/stores";
  import { copyToClipboard } from "$lib/utils";
  import { platformAdminMembership } from "$lib/utils/organizationContext";
  import Checkbox from "$lib/components/common/Checkbox.svelte";
  import ConfirmDialog from "$lib/components/common/ConfirmDialog.svelte";
  import Clipboard from "$lib/components/icons/Clipboard.svelte";
  import GarbageBin from "$lib/components/icons/GarbageBin.svelte";

  const i18n = getContext("i18n");
  dayjs.extend(localizedFormat);

  const MAX_DAYS = 365;
  const FULL = "full";
  // Checking a scope on chats also covers their artifacts.
  const IMPLIES: Record<string, string> = {
    "chats:read": "artifacts:read",
    "chats:write": "artifacts:write",
  };
  $: SCOPES = [
    {
      id: FULL,
      label: $i18n.t("Full access"),
      hint: $i18n.t("Everything you can do in the app"),
    },
    {
      id: "chats:read",
      label: $i18n.t("Read chats"),
      hint: $i18n.t("Includes their artifacts"),
    },
    { id: "artifacts:read", label: $i18n.t("Read artifacts"), hint: "" },
    {
      id: "chats:write",
      label: $i18n.t("Write chats"),
      hint: $i18n.t("Includes their artifacts"),
    },
    { id: "artifacts:write", label: $i18n.t("Write artifacts"), hint: "" },
    {
      id: "users:read",
      label: $i18n.t("Read users"),
      hint: $i18n.t("Includes groups, organizations, and invitations"),
    },
    {
      id: "users:write",
      label: $i18n.t("Write users"),
      hint: $i18n.t("Includes groups, organizations, and invitations"),
    },
    {
      id: "admin:read",
      label: $i18n.t("Read admin settings"),
      hint: $i18n.t("Includes models and skill packs"),
    },
    {
      id: "admin:write",
      label: $i18n.t("Write admin settings"),
      hint: $i18n.t("Includes models and skill packs"),
    },
  ];
  // Only platform admins can give a key these.
  const ADMIN_ONLY = ["users:read", "users:write", "admin:read", "admin:write"];
  $: isAdmin = !!platformAdminMembership($organizations);
  $: offered = SCOPES.filter((s) => isAdmin || !ADMIN_ONLY.includes(s.id));

  let show = false;
  let keys: ApiKey[] = [];
  let name = "";
  let days = 90;
  let scopes: string[] = [];
  let creating = false;
  // The new key, shown until dismissed. It can't be shown again after that.
  let created: string | null = null;
  let copied = false;
  let deleteId = "";
  let showDeleteConfirm = false;

  $: if (show) loadKeys();
  $: validDays = Number.isInteger(days) && days >= 1 && days <= MAX_DAYS;
  $: valid = name.trim() !== "" && scopes.length > 0 && validDays;

  const loadKeys = async () => {
    try {
      keys = await getAPIKeys(localStorage.token);
    } catch (error) {
      toast.error(`${error}`);
    }
  };

  // The checked scope that already covers this one, if any.
  const coveredBy = (scope: string, checked: string[]) =>
    checked.includes(FULL) && scope !== FULL
      ? FULL
      : Object.keys(IMPLIES).find(
          (s) => IMPLIES[s] === scope && checked.includes(s),
        );

  const toggle = (scope: string, on: boolean) => {
    scopes = on ? [...scopes, scope] : scopes.filter((s) => s !== scope);
    if (scope === FULL && on) scopes = [FULL];
    // A scope a checked one covers is not sent on its own.
    scopes = scopes.filter((s) => !coveredBy(s, scopes));
  };

  const scopeLabel = (key: ApiKey) =>
    SCOPES.filter((s) => key.scopes.includes(s.id))
      .map((s) => s.label)
      .join(", ");

  const createHandler = async () => {
    if (!valid || creating) return;
    creating = true;
    try {
      const res = await createAPIKey(localStorage.token, {
        name: name.trim(),
        scopes,
        expires_in_days: days,
      });
      created = res.key;
      name = "";
      scopes = [];
      await loadKeys();
    } catch (error) {
      toast.error(`${error}`);
    } finally {
      creating = false;
    }
  };

  const deleteHandler = async () => {
    try {
      await deleteAPIKey(localStorage.token, deleteId);
      keys = keys.filter((k) => k.id !== deleteId);
    } catch (error) {
      toast.error(`${error}`);
    }
  };
</script>

<div class="flex justify-between items-center text-sm">
  <div class="my-1.5 text-sm font-medium">{$i18n.t("API keys")}</div>
  <button
    class="btn-secondary"
    type="button"
    on:click={() => {
      show = !show;
    }}>{show ? $i18n.t("Hide") : $i18n.t("Show")}</button
  >
</div>

{#if show}
  <div class="flex flex-col gap-4 py-2 text-xs">
    {#if created}
      <div class="flex flex-col gap-2 rounded-lg border border-line-strong p-3">
        <div class="font-medium text-sm">
          {$i18n.t("Copy this key now. You won't be able to see it again.")}
        </div>
        <div class="flex items-center gap-1.5">
          <input
            class="field-outline font-mono text-xs flex-1"
            readonly
            value={created}
            aria-label={$i18n.t("New API key")}
            on:focus={(e) => e.currentTarget.select()}
          />
          <button
            type="button"
            class="p-1.5 rounded-xl hover:bg-tint transition"
            aria-label={$i18n.t("Copy key")}
            title={$i18n.t("Copy key")}
            on:click={async () => {
              copied = await copyToClipboard(created ?? "");
            }}
          >
            <Clipboard />
          </button>
        </div>
        {#if copied}
          <div class="text-muted">{$i18n.t("Copied to clipboard")}</div>
        {/if}
        <div class="flex justify-end">
          <button
            type="button"
            class="btn-secondary"
            on:click={() => {
              created = null;
              copied = false;
            }}>{$i18n.t("Done")}</button
          >
        </div>
      </div>
    {/if}

    {#if keys.length}
      <ul class="flex flex-col gap-1.5">
        {#each keys as key (key.id)}
          {@const expired = key.expires_at <= dayjs().unix()}
          <li
            class="flex items-center justify-between gap-3 rounded-lg border border-line-strong px-3 py-2"
          >
            <div class="flex flex-col min-w-0">
              <span class="font-medium truncate">{key.name}</span>
              <span class="font-mono text-muted">{key.prefix}…</span>
              <span class="text-muted">{scopeLabel(key)}</span>
              <span
                class={expired
                  ? "text-red-600 dark:text-red-400"
                  : "text-muted"}
              >
                {$i18n.t("Created {{DATE}}", {
                  DATE: dayjs.unix(key.created_at).format("ll"),
                })}
                ·
                {expired
                  ? $i18n.t("Expired {{DATE}}", {
                      DATE: dayjs.unix(key.expires_at).format("ll"),
                    })
                  : $i18n.t("Expires {{DATE}}", {
                      DATE: dayjs.unix(key.expires_at).format("ll"),
                    })}
              </span>
            </div>
            <button
              type="button"
              class="p-1.5 rounded-xl hover:bg-tint transition shrink-0"
              aria-label={$i18n.t("Delete key")}
              title={$i18n.t("Delete key")}
              on:click={() => {
                deleteId = key.id;
                showDeleteConfirm = true;
              }}
            >
              <GarbageBin />
            </button>
          </li>
        {/each}
      </ul>
    {:else}
      <div class="text-muted">{$i18n.t("No API keys yet.")}</div>
    {/if}

    <form class="flex flex-col gap-3" on:submit|preventDefault={createHandler}>
      <div class="text-sm font-medium">{$i18n.t("New key")}</div>
      <label class="flex flex-col">
        <span class="mb-1 text-muted">{$i18n.t("Name")}</span>
        <input
          class="field-outline"
          maxlength="100"
          placeholder={$i18n.t("What will use this key?")}
          bind:value={name}
        />
      </label>

      <fieldset class="flex flex-col gap-1.5">
        <legend class="mb-1 text-muted">{$i18n.t("Access")}</legend>
        {#each offered as scope (scope.id)}
          {@const covered = coveredBy(scope.id, scopes)}
          <div class="flex items-center gap-2">
            <Checkbox
              state={scopes.includes(scope.id) || (covered && covered !== FULL)
                ? "checked"
                : "unchecked"}
              disabled={!!covered}
              on:change={(e) => toggle(scope.id, e.detail === "checked")}
            />
            <span class={covered ? "opacity-50" : ""}>
              {scope.label}
              {#if scope.hint}<span class="text-muted">· {scope.hint}</span
                >{/if}
            </span>
          </div>
        {/each}
      </fieldset>

      <label class="flex flex-col">
        <span class="mb-1 text-muted">{$i18n.t("Expires after (days)")}</span>
        <input
          class="field-outline"
          type="number"
          min="1"
          max={MAX_DAYS}
          step="1"
          required
          bind:value={days}
        />
      </label>
      <div class="-mt-2 text-muted">
        {validDays
          ? $i18n.t("Expires {{DATE}}", {
              DATE: dayjs().add(days, "day").format("LL"),
            })
          : $i18n.t("Choose between 1 and {{MAX}} days.", { MAX: MAX_DAYS })}
      </div>

      <div class="flex justify-end">
        <button
          class="btn-primary disabled:opacity-50 disabled:cursor-not-allowed"
          type="submit"
          disabled={!valid || creating}
        >
          {$i18n.t("Create key")}
        </button>
      </div>
    </form>
  </div>
{/if}

<ConfirmDialog
  bind:show={showDeleteConfirm}
  title={$i18n.t("Delete API key?")}
  message={$i18n.t("Anything using this key will stop working right away.")}
  confirmLabel={$i18n.t("Delete")}
  on:confirm={deleteHandler}
/>
