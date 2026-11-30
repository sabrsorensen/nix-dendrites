# Architecture guide

## Purpose

This repository uses Dendritic Nix to make host intent easy to see and shared
behavior easy to change. The desired experience is that enabling a feature,
adding a service, or understanding a host should require reading a small,
direct fact block—not following descriptor builders and several layers of
imports.

This document is normative. Prefer a small, explicit exception over a new
abstraction that obscures which host receives what.

## The model: broadcast and gate

`import-tree` imports every Nix file in `modules/` unless its path contains
`/_`. NixOS configuration modules register themselves in
`flake.modules.nixos`; flake tooling may instead use ordinary flake-parts
interfaces. A host configuration broadcasts the complete NixOS registry:

```nix
modules = builtins.attrValues config.flake.modules.nixos ++ [ hostFacts ];
```

There is intentionally no `all.nix`, category aggregator, or per-host list of
generic module imports. Adding a reusable module must not require updating a
central list.

Broadcasting means every reusable module is evaluated for every NixOS host.
Therefore a reusable module must be safe when its capability is absent and use
`lib.mkIf` to activate its configuration. Examples:

```nix
lib.mkIf config.my.host.features.docker { virtualisation.docker.enable = true; }
lib.mkIf config.my.host.services.samba { services.samba.enable = true; }
lib.mkIf config.my.host.is.rpi { /* RPi defaults */ }
```

Do not conditionally import an ordinary reusable broadcast module from a host.
That recreates the hidden selection graph this structure removes. Inputs whose
option surfaces are unsafe to broadcast remain explicit output-boundary
exceptions.

## Home Manager features follow the same model

Home Manager programs are broadcast through `flake.modules.homeManager` and
must be composed once at the managed-user boundary. Do not create a
`flake.modules.nixos.home-<program>` module whose only job is importing an
equivalent Home Manager module for a user; that is a second, mislabeled module
registry.

Each public Home Manager feature appends its self-gating module to
`dendritic.homeManagerModules`. `sam-home` receives that completed list from
flake composition and imports it once. This is deliberately a list of module
values, not an attrset read from `inputs.self` or `config.flake`: reading the
flake output from the nested NixOS/Home Manager evaluation would create a
fixpoint cycle.

Instead, a Home Manager module owns its options and self-gates on a flat Home
Manager feature boolean, while the NixOS Home Manager boundary sets the desired
feature values from visible host facts. A standalone Home Manager configuration
sets the same values directly. Conceptually:

```nix
# Home Manager module
options.my.features.vim = lib.mkEnableOption "Vim";
config = lib.mkIf config.my.features.vim {
  programs.vim.enable = true;
};

# NixOS-managed user's Home Manager configuration
my.features.vim = config.my.host.features.vim;
```

The NixOS layer therefore establishes a user, imports the Home Manager
broadcast set once, and declares feature state; it does not enumerate or import
individual programs. Every broadcast Home Manager module must be safe when its
feature is false. Home Manager-only programs such as Firefox, VS Code, shells,
editors, and CLI tools publish only a `homeManager` module. A module publishes
both NixOS and Home Manager variants only when it has distinct system and user
configuration (for example, a system service plus user integration, or NixOS
cache policy plus a user package).

One public feature may activate several related broadcast modules. Fish is the
example: `my.features.fish` selects the shell as a whole, while the separately
maintained Fish capability modules gate on narrow values such as
`my.fish.deploy.enable`. Use this shape when the
pieces are useful implementation units but are not independent user-facing
features.

Copyable examples of the public broadcast/private-content split live in
[`templates/broadcast-content/`](templates/broadcast-content/README.md).

## Host facts are the interface

Every host declares its intent directly in `my.host`:

```nix
my.host = {
  name = "Kamino";
  formFactor = "laptop";
  platform = "generic";
  roles = { workstation = true; builder = true; };
  features = { gui = true; docker = true; nvidia = true; };
  services = { minecraft = true; };
};
```

Use the buckets consistently:

- `roles`: operational responsibilities—`workstation`, `server`, and `builder`.
- `platform`: OS/hardware integration—`generic`, `rpi`, `steamdeck`, or `wsl`.
- `formFactor`: physical/operational shape—`laptop`, `desktop`, `handheld`,
  `server`, or `vm`.
- `features`: a local capability or policy toggle—GUI, Docker, Podman,
  firmware, NVIDIA, Flatpak, Steam, the personal MCP client profile, and
  desktop tools.
- `services`: a system service intentionally hosted there—Samba, Scrutiny,
  Minecraft, DNS/DHCP, and later service-stack entries.
- `tags`: rare grouping or exception labels.
- `is`: derived, read-only booleans for module authors.

Module authors normally read `my.host.is.*` for broad classifications and
`my.host.features.*` or `my.host.services.*` for concrete activation. Avoid
host-name checks except for genuine hardware-edge facts.

Some feature facts are aggregate conveniences. They should set component
feature defaults with `lib.mkDefault`; reusable modules should still gate on
the component feature they implement. For example, `features.gui` defaults on
components such as `audio`, `appimage`, `desktop`, `firefox`, `konsole`,
`plymouth`, and `wayland`, while `features.decky` defaults on `deckyLoader`,
`deckyCatalog`, and `deckyPlugins`. The same pattern applies to aggregate
persistence flags such as `impermanence`. Keep unrelated clients separate: the Atuin client is selected
by `features.atuin`, while the Atuin sync server is selected by
`services.atuinServer`. A host can keep the aggregate enabled and disable or
force-enable a component when needed.

The current persistence provider is impermanence; Pabu is the first host to
enable it (btrfs root rolled back to a blank snapshot each boot, state under
`/persist`).
The recorded assessment of Preservation as a future replacement is in
[`preservation-investigation.md`](preservation-investigation.md); do not begin
a provider migration until selecting the first ephemeral-root host.

## Module directory responsibilities

- `system/`: baseline NixOS policy, host-fact schema, locale, boot presentation,
  local DNS, and NixOS-wide Nix integrations in `system/nix/`.
- `platforms/`: reusable OS or hardware integration layers such as RPi, WSL,
  Steam Deck, and x86 defaults. They gate on `my.host.platform`.
- `features/`: optional user-facing or local-host capabilities. A grouped
  feature owns its implementation and non-Nix assets together.
- `services/`: hosted service implementations. Service-specific scripts and
  templates live beside the service module, as with `dhcp-coredns/`.
- `home/`: reusable Home Manager policy and its user-facing assets.
- `tooling/`: repository, deployment, and command-line workflow support;
  tooling-only Nix integrations live in `tooling/nix/`.
- `hosts/`: host outputs and genuine host-local facts only.

`flake.nix` is the repository entrypoint. `modules/dendritic/dendritic.nix`
owns its Dendritic/flake-file bootstrap and repository-wide flake inputs; it
is not a separate integration category.

### Historical note: the host-model rewrite

An earlier migration experiment established the principles behind this layout:
outputs should map directly to adjacent host modules; reusable modules should
be discovered and self-gate from host facts; and host files should contain only
facts plus real hardware, filesystem, networking, or other one-off edge data.
That avoids separate family descriptors, host registries, registration builders,
and generated per-host Home Manager modules.

The migration strategy was deliberately incremental: retain an adapter around
the existing implementation, move a shared module only once its gating
interface is understood, then replace each host adapter with direct host-edge
imports. Platform image and lifecycle behavior belongs with the relevant RPi or
Steam Deck host, rather than in registration helpers. This is historical design
rationale, not an instruction to revive the experimental repository.

### Historical note: content and RPi migration

The content-splitting migration treated payload configuration as durable and
assembly glue as replaceable. Private `_` paths hold implementation details that
should not be broadcast automatically; public modules select, gate, and compose
that content. Keep topology and host context explicit enough that shared
declarations can be reused without mutating services directly.

A separate RPi alignment proposal aimed to express scenario differences as data
behind one primary RPi interface, while retaining explicit RPi-specific image,
hardware, and lifecycle behavior. Its migration rule was behavioral parity
first: align the family incrementally and do not treat structural cleanup as a
reason to change deployed behavior. These are historical notes, not a pending
descriptor-model migration.

## Docker and Podman are separate choices

`features.docker` and `features.podman` are deliberately separate. A generic
`containers` switch made it unclear which runtime was selected and could enable
both. A host must state the runtime it wants. A service that needs OCI
containers should not silently select one for the host.

## Native capability first

Prefer the native NixOS option surface when it expresses the host capability.
When an input provides a safe NixOS option-provider module, import it through a
bootstrap-delayed broadcast module and gate its configuration with host facts.
For example, `nix-flatpak` exposes declarative Flatpak package management to
all hosts, but only hosts with `features.flatpak` receive any Flatpak state.

## Host directories are organization, not assembly

Keep host-specific files together:

```text
modules/hosts/kamino/
  host.nix       # output and visible facts
  hardware.nix   # self-gating hardware, disks, boot, network edge facts
  users.nix      # if truly host-specific
```

Each public file is independently discovered by `import-tree`. It may use a
private `_` helper in the same directory, but public host files must not form a
feature or service import aggregator. Host directories communicate locality to
humans, while self-gating preserves the broadcast model for Nix.

Put device UUIDs, bootloader configuration, physical interfaces, disk layouts,
and exceptional hardware quirks here. Keep broad policy out of these files.

## Host-specific overrides

A host-specific concern is a public file `modules/hosts/<host>/<concern>/<concern>.nix`
that registers `flake.modules.nixos.<concern>-<host>`, `lib.mkIf`-gated on
`config.my.host.name == "<Host>"`, importing a private `_<concern>.nix` payload
in the same directory. It is still broadcast to every host like any other
module; only the gate is host-specific. `hardware-zaphodbeeblebrox`,
`disk-zaphodbeeblebrox`, and `services-atlasuponraiden` are the reference
shape. Never conditionally *import* one of these from a host output — the gate
lives inside the module.

The same shape carries a per-host override of a **broadcast feature that owns a
large mostly-shared settings body** (captured desktop state, input-device ids,
per-machine tuning — `programs.plasma` is the worked example):

```text
modules/features/plasma/_plasma.nix      # shared base, gated on my.features.plasma
modules/hosts/kamino/plasma/plasma.nix   # registers flake.modules.nixos.plasma-kamino
modules/hosts/kamino/plasma/_plasma.nix  # Kamino's delta — a bare programs.plasma attrset
```

```nix
# modules/hosts/kamino/plasma/plasma.nix
flake.modules.nixos = lib.optionalAttrs (inputs ? plasma-manager) {
  plasma-kamino =
    { config, lib, ... }:
    lib.mkIf
      (
        config.my.host.name == "Kamino"
        && config.my.host.features.plasma
        && config.my.host.home.enable
      )
      {
        home-manager.users.${config.my.host.home.username}.programs.plasma = import ./_plasma.nix;
      };
};
```

Rules:

- The base module keeps only keys whose value is identical on every host that
  has the feature. Anything host-only moves entirely into the per-host payload,
  so base and delta merge with no conflict and no `lib.mkForce`. A key shared
  by most hosts but differing on one or two may stay in the base as
  `lib.mkDefault` (e.g. `kxkbrc.Layout.VariantList`, `kwinrc.Xwayland.Scale`),
  with the outliers setting their own value.
- The per-host module self-gates on `my.host.name` plus the feature and
  `home.enable` booleans. It is broadcast, not conditionally imported.
- It reaches Home Manager by setting `home-manager.users.<user>.programs.<x>`
  from the NixOS side. It does not append to `dendritic.homeManagerModules` —
  that list is fixed at flake composition and cannot be host-aware.
- Wrap the registration in `lib.optionalAttrs (inputs ? <input>)` when the
  feature's own module is guarded on an optional flake input.
- Start a port from verbatim rc2nix output, then drop runtime-state keys before
  splitting between base and host: generated UUIDs (activities, virtual
  desktops, and `Tiling/<uuid>` sections keyed by them), timestamps
  (`ViewPropsTimestamp`), notification `Seen` flags, dialog geometry and
  history, `/nix/store` paths, and values derived from the active colour scheme
  (`kdeglobals.WM.*`). Keep genuine host facts such as input-device ids and the
  existing wallet name. If a dropped key carried a real choice (e.g. a tiling
  layout), re-express it some other way rather than pinning the UUID.

To resplit after editing host state: evaluate
`config.home-manager.users.<user>.programs.<x>` for each host, diff the rendered
attrsets, move the identical intersection to the base and everything else to the
per-host payloads.

## Desktop sessions

`features.plasma`, `features.hyprland` and `features.niri` are independent
sessions that can coexist on one host. `features.plasma` owns both halves of
Plasma in `modules/features/plasma/`: the system session (`_plasma-nixos.nix`,
also used on the Steam Deck under Jovian) and the plasma-manager user config.
`features.desktop` is the session-agnostic layer under them (X server,
geoclue, the portal service) and defaults `features.plasma` on.
`features.desktop`, `features.hyprland` and `features.niri` all default
`features.sddm` on (in `_host-context.nix`), and SDDM is the one greeter that
lists them. Each compositor uses the native NixOS module
(`programs.hyprland` / `programs.niri`) for the session, portals and polkit,
plus the native Home Manager module (`wayland.windowManager.*`) for its config,
with the HM package or portal set to `null` where NixOS already provides it.
`features.noctalia` is a shell, not a session: the compositors spawn it at
startup instead of using its `graphical-session.target` unit, which would also
start it inside Plasma.

Two nixpkgs modules silently conflict with established config once niri is
enabled. Both are resolved in `modules/features/niri/_niri-nixos.nix`:

- niri and plasma6 both `mkDefault` `services.displayManager.defaultSession`.
  Plasma stays the default at priority 900, so a plain host value still wins.
- niri enables gnome-keyring, which `mkDefault`-enables `gcr-ssh-agent`, and
  that asserts against the repo-wide `programs.ssh.startAgent`. The OpenSSH
  agent wins.

Validate a session change by enabling it in memory with `extendModules` on a
host that has Plasma and on one that doesn't, then confirm every other host's
toplevel `drvPath` is unchanged.

## Architecture versus integration roles

CPU architecture and platform integration are different concerns:

- Steam Deck is `x86_64-linux`; it receives the normal x86 layer.
- Steam Deck has `platform = "steamdeck"`. Its first-class platform module
  provides reusable hardware, boot, Jovian, and Decky behavior, gated by that
  platform and narrower Steam Deck features where appropriate.
- Raspberry Pi is an aarch64 host with `platform = "rpi"`; shared Pi defaults
  belong in an RPi-gated module, while each board's boot and network facts stay
  in its host directory.
- WSL is identified by `platform = "wsl"`. Its current output also declares
  `formFactor = "vm"`, so module policy must use the platform rather than treating
  that form factor as a WSL discriminator.

Home Manager modules should consume `my.host.home.username` and
`my.host.home.homeDirectory` rather than translating platform names into account
names themselves. The shared default is `sam` everywhere except WSL, where it is
`ssorensen`; host facts may override those values if a future host needs a
different primary Home Manager account.

- Claude Code's own MCP servers (Arr, Context7, GitHub) are declared in
  `programs.claude-code.mcpServers` (modules/home/claude/_claude-code.nix), so
  they follow `features.claude`; `enableMcpIntegration` adds the shared
  `programs.mcp` servers (mcpCommon), with Claude Code's entries taking
  precedence. WSL keeps its separately declared work MCP configuration.

Do not create a separate architecture layer merely because a machine has a
special integration stack.

## Services and publication

Service enablement belongs in the visible host facts:

```nix
my.host.services.scrutiny = true;
```

The service module owns the implementation and gates on that fact. When a
service needs host-specific data (storage path, public name, credentials
reference), add that data alongside the service declaration in the host-facing
schema rather than putting it in an import helper or a hidden descriptor.

Reverse-proxy and local-DNS publication are shared service concerns. Build a
small, explicit publication interface before porting services that need it;
do not copy a service module while dropping its publication behavior or revive
a hidden central service importer.

The local-DNS interface is `my.localDns.records`: a service publishes short
hostnames there and may omit `ip` when its host has `my.host.address`. The
derived `my.localDns.publishedRecords` contains only concrete records and is
the interface DNS authorities consume. Host-edge network modules own the
address; services own only the names they publish.

The flake-level collector reads `publishedRecords` from ordinary host outputs.
DNS authorities do not collect themselves; their bootstrap records remain
explicit. This avoids a Nix evaluation cycle while keeping service publication
decentralized.

## Inputs and bootstrap safety

Use `flake-file`, `flake-parts`, and the Dendritic bootstrap in
`modules/dendritic/dendritic.nix`. Declare a bootstrap input there, or declare an
integration input beside the module that consumes it, then regenerate:

```bash
nix run .#write-flake
```

`flake.nix` is generated. The `/_` path convention excludes private helpers
and bootstrap-delayed input consumers from automatic discovery; it is not a
substitute for `all.nix` or a general module-grouping mechanism.

The Firefox custom-add-on source list and pinned generated package set live in
`modules/home/firefox/firefox-addons/` as an internal Firefox component; refresh
them with `nix run .#update-firefox-addons`. This update tool is exported by the
Firefox add-ons updater module and installed on hosts with
`my.deployment.localFlakePath`, along with `nix-auto-follow`, the formatter, and
flake-writing tools. It performs AMO lookups only when explicitly invoked;
normal evaluation and deployment use the pinned generated Nix file.

When an input provides a NixOS module that is safe to import everywhere, use a
public bootstrap module plus a private `/_` delayed module: the public file
declares or waits for the flake input, and the delayed file registers a
broadcast NixOS module that imports the input module. Gate its configuration,
not its import, with `my.host` facts. This makes the input's options shared
vocabulary without enabling its behavior everywhere.

Keep a NixOS input host-scoped only when importing it is itself unsafe: for
example, it has unconditional platform behavior, assertions, incompatible
evaluation, or special-argument requirements. Record that exception and why.

### Platform inputs: Jovian and NixOS-WSL

Both platform inputs are imported by their broadcast platform module on every
host, so their option names (`jovian.*`, `wsl.*`) are shared vocabulary and
steamdeck/wsl modules can set them under their own `platform` gate.
`lib.mkIf` gates configuration values, not the evaluation of option names, so
host-scoping the import instead would force every module that sets those
options to be host-scoped too.

Broadcasting an input is only safe once its **unconditional** config has been
audited. Check each module's top-level `config` (and bare top-level
attributes) for anything not behind the input's own enable option.

- **NixOS-WSL** (`modules/platforms/wsl/nixos-wsl/nixos-wsl.nix`): everything
  is behind `wsl.enable`. Its one unconditional value, `recovery.nix`'s
  `wsl.extraBin`, is only consumed under `wsl.enable`. Safe as is.
- **Jovian** (`modules/platforms/steamdeck/_steamdeck/jovian/jovian.nix`): two
  modules leak. `modules/jovian/overlay.nix` adds Jovian's package overlay
  (gamescope, mangohud, steam, ...) unconditionally, which silently replaced
  those packages on every desktop and cost cache hits for everything built on
  them (Bottles was being built locally on Kamino). `modules/jovian/workarounds.nix`
  defaults `ignoreMissingKernelModules = true`, making `makeModulesClosure`
  tolerate missing initrd kernel modules on every host. The platform module
  removes `overlay.nix` via `disabledModules`, re-adds
  `inputs.jovian-nixos.overlays.default` only for `platform = "steamdeck"`,
  and defaults the workaround to `platform == "steamdeck"`.

Rule: prefer neutralising an input's specific unconditional modules
(`disabledModules` + re-adding the behaviour under the platform gate) over
host-scoping its whole option surface. Re-audit after bumping such an input.
Validate by comparing every host's `config.system.build.toplevel.drvPath`
before and after: platform hosts should be unchanged, and other hosts should
lose only the leaked behaviour.

### Kernel selection

`modules/system/kernel/` owns the repo-wide `boot.kernelPackages` default:
`pkgs.linuxPackages_latest` at `lib.mkOverride 900`, for every host except
`platform = "steamdeck"`, which keeps Jovian's Valve kernel (`mkDefault`).
Priority 900 deliberately outranks input `mkDefault`s such as
nixos-hardware's `raspberry-pi-4` `linux_rpi` kernel, while any plain host
definition (priority 100) still wins. On WSL `boot.kernel.enable = false`, so
the value has no effect there.

A host-specific override is a plain `boot.kernelPackages = ...;` in that
host's `hosts/<host>/hardware/_hardware.nix` payload, with a comment giving
the reason. Do not add a second priority-900 definition in a platform or
feature module; it would conflict with the default.

`_latest` moves to each new mainline series when nixpkgs bumps it, so a
routine `nix flake update` can bring a new major kernel with it. Out-of-tree
modules such as the stable NVIDIA driver are not marked broken on newer
kernels, so they fail at build time rather than at evaluation. If a bump
breaks a host (e.g. NVIDIA on Kamino/ZaphodBeeblebrox), pin that host to the
previous series, e.g. `boot.kernelPackages = pkgs.linuxPackages_7_2;`, in its
hardware payload. Record the pin in docs/upstream-tracking.md and remove it
once the driver catches up.

Raspberry Pi hosts use the generic aarch64 kernel. cache.nixos.org has it
along with the active Nixpkgs firmware packages. Neither `linux_rpi` build is
cached anywhere: not nixpkgs' `linuxPackages_rpi4` (deprecated), and not
nixos-hardware's `raspberry-pi/common/kernel.nix`, since nixos-hardware
publishes no binary cache or Hydra jobset. The retired `nixos-raspberrypi`
Cachix cache is neither required nor trusted. Do not switch a Pi host to a
`linux_rpi` package set just because it sounds more specific. First confirm
that `https://cache.nixos.org/<hash>.narinfo` exists for the exact kernel
derivation. An otherwise-valid downstream kernel can turn routine DNS-rule
changes into a multi-hour local rebuild.

Secrets are data inputs, not architecture. A host hardware module may read a
UUID from the secrets input directly when that is the source of truth, but it
must not import configuration from another repository.

## Editing discipline

Before patching an existing file, read its current contents from disk in the
current worktree. Do not patch from memory, an earlier terminal result, a chat
excerpt, or an assumed version of the file. Other work may have changed it,
and a patch should preserve those changes intentionally.

After a patch fails to apply, stop and re-read the target before trying again.
Do not broaden context or force a replacement based on the stale version.

Before creating a file, verify that its parent directory exists. Create the
directory explicitly when needed, then add the file. Do not assume a patch or
write operation will create missing parent directories; this keeps failures
clear and avoids partially applied migrations.

## Validation

Nix reads the Git snapshot. Intent-add new files before evaluation:

```bash
git add -N path/to/new-file.nix
```

Use focused evaluation while a host is being ported:

```bash
nix eval .#nixosConfigurations.kamino.config.system.build.toplevel.drvPath
```

Use `nix flake show` to verify output discovery. Run `nix flake check` only
when each output being checked has its real boot and filesystem configuration.
An assertion about a missing root filesystem is an honest indication that a
host edge has not yet been ported, not a reason to weaken the check.

`nix flake check --no-build` composes configurations but does not necessarily
force every system top-level derivation. Before a first activation, evaluate
the exact target's `config.system.build.toplevel.drvPath`; this catches
activation-only errors such as an unresolved `/etc` entry.

Build-time checks also apply to generated helper scripts. `writeShellApplication`
uses ShellCheck, so deletion commands must guard every path component (for
example, `${var:?}`) rather than relying only on earlier validation.

### Atlas dual ESP intent

Atlas has two EFI system partitions so the machine remains bootable after one
boot disk fails. The secondary ESP must contain the same current bootloader,
entries, kernels, and initrds as the primary. The implementation may change,
but it must synchronize additions and deletions after every bootloader update.

Do not remove or stop synchronizing the second ESP merely to make evaluation
pass. Validate changes with a real bootloader update and a recovery boot from
the secondary disk.

## Record lessons when they are learned

When implementation, evaluation, or a user decision reveals a non-obvious
constraint, add the lesson to this document in the same change (or create a
short focused document linked here). Record:

1. the decision or observed behavior;
2. why it matters;
3. the rule or preferred pattern that follows; and
4. the validation that demonstrated it, when applicable.

Examples include the Docker-versus-Podman split, Steam Deck being x86 plus a
private Jovian role bundle, `imports` not being placeable behind `mkIf`, and
keeping host-specific files together without using them as an import
aggregator.

Do not rely on chat history, memory, or a future maintainer rediscovering the
same failure mode. If it was expensive or surprising to learn, document it.

## Use focused operational records

When a change leaves long-lived operational work, create or update a short,
focused document beside the relevant concern, as with the PostgreSQL and
Preservation investigations. Do not recreate a global migration tracker after
the migration has closed.
