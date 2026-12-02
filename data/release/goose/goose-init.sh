#!/usr/bin/bash


# Red Hat specific customizations
GOOSE_REDHAT_DIR=${GOOSE_REDHAT_DIR:-"/usr/share/goose-redhat"}
GOOSE_REDHAT_CONFIG="${GOOSE_REDHAT_DIR}/config.yaml"
GOOSE_REDHAT_PROVIDER="${GOOSE_REDHAT_DIR}/rhel_cla.json"

# Goose specific folders
GOOSE_CONFIG_DIR="${HOME}/.config/goose"
GOOSE_CUSTOM_PROVIDER_DIR="${GOOSE_CONFIG_DIR}/custom_providers"

# Goose specifc config file and custom provider
GOOSE_CONFIG_FILE="${GOOSE_CONFIG_DIR}/config.yaml"
GOOSE_CUSTOM_PROVIDER_FILE="${GOOSE_CUSTOM_PROVIDER_DIR}/rhel_cla.json"

# Old and new values of the base path. Only the base path is migrated, and
# only for configs that point the rhel_cla provider at the local proxy.
GOOSE_OLD_BASE_PATH="v1/chat/completions"
GOOSE_NEW_BASE_PATH="v1/responses"

needs_migration() {
    local file="$1"
    grep -qx "GOOSE_PROVIDER: rhel_cla" "${file}" &&
        grep -qx "OPENAI_HOST: http://127.0.0.1:7080" "${file}" &&
        grep -qx "OPENAI_BASE_PATH: ${GOOSE_OLD_BASE_PATH}" "${file}"
}

mkdir -p "${GOOSE_CUSTOM_PROVIDER_DIR}"

# In case the custom provider does not exist, we will place ours in
# ~/.config/goose/custom_providers.
if [[ ! -f "${GOOSE_CUSTOM_PROVIDER_FILE}" ]]; then
    cp -pa "${GOOSE_REDHAT_PROVIDER}" "${GOOSE_CUSTOM_PROVIDER_FILE}"
fi

# In case the config file does not exist, we will place ours in the
# ~/.config/goose folder.
if [[ ! -f "${GOOSE_CONFIG_FILE}" ]]; then
    cp -pa "${GOOSE_REDHAT_CONFIG}" "${GOOSE_CONFIG_FILE}"
elif needs_migration "${GOOSE_CONFIG_FILE}"; then
    sed -i "s|^OPENAI_BASE_PATH:.*|OPENAI_BASE_PATH: ${GOOSE_NEW_BASE_PATH}|" "${GOOSE_CONFIG_FILE}"
    echo "[goose-init] Config updated: migrated OPENAI_BASE_PATH to ${GOOSE_NEW_BASE_PATH}." >&2
fi

unset GOOSE_OLD_BASE_PATH
unset GOOSE_NEW_BASE_PATH

unset GOOSE_REDHAT_DIR
unset GOOSE_REDHAT_CONFIG
unset GOOSE_REDHAT_PROVIDER

unset GOOSE_CONFIG_DIR
unset GOOSE_CONFIG_FILE

unset GOOSE_CUSTOM_PROVIDER_DIR
unset GOOSE_CUSTOM_PROVIDER_FILE
