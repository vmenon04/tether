#!/usr/bin/env bash
# Installs Tether on a Mac, without Docker. Running it again finishes or repairs an install;
# a newer release's copy of it updates one, and puts the old version back if that fails.
#
#   curl -fsSL https://github.com/vmenon04/tether/releases/latest/download/install_mac.sh | bash
#
# Options, after `bash -s --` when piped:
#   --yes             ask nothing; use the defaults and the options below
#   --timezone ZONE   the zone that defines a day (default: this Mac's)
#   --age YEARS       estimates the maximum heart rate, for Strain
#   --whoop-app       the WHOOP app is still used with this band
#   --replace-drain   replace an existing automatic drain to a server
#   --from FILE       install this tether-<version>.tar.gz instead of downloading it
#
# Everything runs from main(), called on the last line, so a download that is cut off does
# nothing. macOS ships bash 3.2: nothing newer is used.
set -euo pipefail

# Filled in for each release by scripts/build_mac_release.sh.
version=""
sha256=""

docker_docs="https://github.com/vmenon04/tether#readme"
root="$HOME/Library/Application Support/tether"

fail() {
    printf '\n%s\n' "$*" >&2
    exit 1
}

# Piped into bash, stdin is this script, so questions go to the terminal.
ask() { # <question> <default>; the answer is in $answer
    printf '%s ' "$1" >/dev/tty
    IFS= read -r answer </dev/tty || fail "No answer. Nothing more was changed."
    answer="${answer:-$2}"
}

is_yes() { case "$1" in [Yy] | [Yy][Ee][Ss]) return 0 ;; *) return 1 ;; esac }
is_age() { [[ "$1" =~ ^[0-9]{2,3}$ ]] && [ "$1" -ge 10 ] && [ "$1" -le 110 ]; }
is_zone() { [[ "$1" =~ ^[A-Za-z0-9_+/-]+$ ]] && [ -f "/usr/share/zoneinfo/$1" ]; }

check_mac() {
    local major free
    [ "$(uname -s)" = Darwin ] || fail "This installs Tether on a Mac. Elsewhere, use Docker: $docker_docs"
    major="$(sw_vers -productVersion | cut -d. -f1)"
    if [ "$(uname -m)" != arm64 ] || [ "$major" -lt 15 ]; then
        fail "Tether needs an Apple Silicon Mac on macOS 15 or later. You can use the Docker install instead: $docker_docs"
    fi
    [ "$(id -u)" -ne 0 ] || fail "Run this as yourself, without sudo."
    free="$(($(df -k "$HOME" | awk 'NR == 2 {print $4}') / 1024 / 1024))"
    if [ "$free" -lt 5 ]; then
        fail "Tether needs about 5 GB free; this Mac has $free GB. Free some space and run this again."
    fi
    # A new Homebrew is not on the PATH until its last step is followed.
    PATH="$PATH:/opt/homebrew/bin"
    command -v brew >/dev/null || fail "Tether needs Homebrew. Install it from https://brew.sh, then run this again."
}

check_existing() { # <replace: yes or empty>; sets $installed
    if [ -L "$root/current" ]; then
        installed="$(basename "$(readlink "$root/current")")"
        if [ "$installed" != "$version" ] &&
            [ "$(printf '%s\n' "$installed" "$version" | sort -V | tail -n 1)" = "$installed" ]; then
            fail "Tether $installed is installed, which is newer than $version. Going back to an older version isn't supported."
        fi
    fi
    if [ -z "$1" ] && { grep -qs '"host"' "$root/auto-drain-config.json" ||
        [ -e "$HOME/Library/LaunchAgents/local.tether.auto-drain.plist" ]; }; then
        fail "This Mac already drains a band automatically, for a server. To replace that with an install on this Mac, run this again with --replace-drain."
    fi
}

install_packages() {
    local package
    for package in postgresql@16 grafana uv; do
        # uv may have been installed another way.
        if [ "$package" = uv ] && command -v uv >/dev/null; then continue; fi
        if brew list --versions "$package" >/dev/null 2>&1; then continue; fi
        echo "Installing $package"
        brew install "$package" </dev/null ||
            fail "Homebrew could not install $package. Its message is above. Fix that and run this again."
    done
}

# Grafana 13 no longer contains its Postgres plugin. It would download that when it starts, with
# twenty others and newer versions later, so Tether turns that off and gets this one here.
install_plugin() {
    local folder="$root/grafana/plugins" name=grafana-postgresql-datasource wanted=14.1.0
    if grep -qs "\"version\": *\"$wanted\"" "$folder/$name/plugin.json"; then return; fi
    echo "Installing Grafana's Postgres plugin"
    mkdir -p "$folder"
    /opt/homebrew/opt/grafana/bin/grafana cli --homepath /opt/homebrew/opt/grafana/share/grafana \
        --pluginsDir "$folder" plugins install "$name" "$wanted" </dev/null >"$work/plugin.log" 2>&1 || {
        cat "$work/plugin.log" >&2
        fail "Grafana's Postgres plugin could not be downloaded. Check the connection and run this again."
    }
}

install_program() { # <archive or empty>
    local folder="$root/releases/$version" archive="$1" log="$HOME/Library/Logs/tether/install.log"
    mkdir -p "$root/releases" "$HOME/Library/Logs/tether"
    chmod 700 "$root" "$HOME/Library/Logs/tether"
    if [ ! -e "$folder/.unpacked" ]; then
        if [ -z "$archive" ]; then
            echo "Downloading Tether $version"
            archive="$work/tether.tar.gz"
            curl -fsSL --retry 3 -o "$archive" \
                "https://github.com/vmenon04/tether/releases/download/v$version/tether-$version.tar.gz" ||
                fail "Tether could not be downloaded. Check the connection and run this again."
        fi
        if [ -n "$sha256" ] && [ "$(shasum -a 256 "$archive" | cut -d' ' -f1)" != "$sha256" ]; then
            fail "The download did not match its checksum, so it was not installed. Run this again."
        fi
        # What an earlier try left. Moved first: services that are starting may still write into
        # it, and a folder that is being written to can't be deleted.
        if [ -e "$folder" ]; then
            mv "$folder" "$root/releases/.replaced-$$"
            rm -rf "${root:?}/releases/.replaced-$$" || true # the next update deletes the rest
        fi
        mkdir "$folder"
        tar -xzf "$archive" -C "$folder" --strip-components 1
        touch "$folder/.unpacked"
    fi
    echo "Installing the Python packages"
    (cd "$folder" && uv sync --frozen --no-dev --group ble --no-editable) </dev/null >"$log" 2>&1 ||
        fail "uv could not install the Python packages. See $log, then run this again."
}

main() {
    local yes="" zone="" age="" whoop_app="" replace="" archive="" answer="" first="" installed=""
    while [ $# -gt 0 ]; do
        case "$1" in
            --yes) yes=yes ;;
            --whoop-app) whoop_app=yes ;;
            --replace-drain) replace=yes ;;
            --timezone | --age | --from)
                [ $# -ge 2 ] || fail "$1 needs a value."
                case "$1" in
                    --timezone) zone="$2" ;;
                    --age) age="$2" ;;
                    --from) archive="$2" ;;
                esac
                shift
                ;;
            *) fail "Unknown option: $1" ;;
        esac
        shift
    done
    [ -z "$zone" ] || is_zone "$zone" || fail "Unknown time zone: $zone. An example is Europe/Paris."
    [ -z "$age" ] || is_age "$age" || fail "The age must be a number of years from 10 to 110."
    if [ -n "$archive" ]; then
        [ -f "$archive" ] || fail "No such file: $archive"
        version="$(basename "$archive")"
        version="${version#tether-}"
        version="${version%.tar.gz}"
    fi
    [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] ||
        fail "This copy of the installer is not from a release. Use the command in its first lines, or --from."

    check_mac
    check_existing "$replace"
    [ -e "$root/tether.env" ] || first=yes

    if [ -z "$yes" ]; then
        (: </dev/tty) 2>/dev/null || fail "There is no terminal to ask questions in. Use --yes to accept the defaults."
        if [ -n "$installed" ] && [ "$installed" != "$version" ]; then
            ask "Update Tether from $installed to $version? [y/N]" n
            is_yes "$answer" || fail "Nothing was changed."
        else
            cat <<TEXT
This installs Tether $version on this Mac:
  - Homebrew packages, where missing: postgresql@16, grafana, uv
  - Tether and its data, in $root
  - the app that shows your numbers, in ~/Applications
  - services that start when you log in: a database, Tether and Grafana
  - the command ~/.local/bin/tether-mac

Its pages have no login. Only this Mac can open them, but that includes other
accounts on it. Your data stays on this Mac:
https://docs.vasumenon.com/tether/privacy/

TEXT
            ask "Continue? [y/N]" n
            is_yes "$answer" || fail "Nothing was changed."
        fi
        if [ -n "$first" ]; then
            if [ -z "$zone" ]; then
                zone="$(readlink /etc/localtime)"
                zone="${zone##*zoneinfo/}"
                while :; do
                    ask "Your time zone? [$zone]" "$zone"
                    is_zone "$answer" && break
                    echo "Not a time zone name. An example is Europe/Paris." >/dev/tty
                done
                zone="$answer"
            fi
            while [ -z "$age" ]; do
                ask "Your age, to estimate your maximum heart rate for Strain? [skip]" skip
                [ "$answer" != skip ] || break
                if is_age "$answer"; then age="$answer"; else echo "A number from 10 to 110, or Enter to skip." >/dev/tty; fi
            done
            if [ -z "$whoop_app" ]; then
                ask "Do you still use the WHOOP app with this band? [y/N]" n
                if is_yes "$answer"; then whoop_app=yes; fi
            fi
        fi
    fi

    work="$(mktemp -d)"
    trap 'rm -rf "${work:?}"' EXIT
    install_packages
    install_program "$archive"
    install_plugin

    cd "$root/releases/$version"
    if [ -n "$installed" ] && [ "$installed" != "$version" ]; then
        .venv/bin/python -m tether.mac switch </dev/null
        return
    fi
    set -- install
    [ -z "$zone" ] || set -- "$@" --timezone "$zone"
    [ -z "$age" ] || set -- "$@" --age "$age"
    [ -z "$whoop_app" ] || set -- "$@" --whoop-app
    [ -z "$replace" ] || set -- "$@" --replace-drain
    .venv/bin/python -m tether.mac "$@" </dev/null
}

main "$@"
