# Mono365 Exchange Online worker — fixed operation allow-list only.
$ErrorActionPreference = "Stop"

function Write-Mono365Response {
    param([Parameter(Mandatory = $true)][hashtable]$Payload)
    $json = $Payload | ConvertTo-Json -Compress -Depth 12
    [Console]::Out.WriteLine("MONO365_JSON:$json")
}

function Fail-Request {
    param(
        [string]$RequestId,
        [string]$Code,
        [string]$Message,
        [bool]$Ambiguity = $false
    )
    Write-Mono365Response @{
        request_id = $RequestId
        ok         = $false
        error_code = $Code
        error_message = $Message
        ambiguity  = $Ambiguity
    }
}

function Ok-Request {
    param(
        [string]$RequestId,
        [hashtable]$Result
    )
    Write-Mono365Response @{
        request_id = $RequestId
        ok         = $true
        result     = $Result
    }
}

function Invoke-AllowedOperation {
    param(
        [string]$Operation,
        [hashtable]$Arguments
    )
    switch ($Operation) {
        "probe_environment" {
            $pwsh = (Get-Command pwsh -ErrorAction SilentlyContinue)
            $powershell_available = $null -ne $pwsh
            $module = Get-Module -ListAvailable -Name ExchangeOnlineManagement |
                Sort-Object Version -Descending |
                Select-Object -First 1
            $installed = $null -ne $module
            $version = if ($installed) { $module.Version.ToString() } else { $null }
            return @{
                powershell_available = $powershell_available
                module_installed     = $installed
                module_version       = $version
                powershell_path      = if ($pwsh) { $pwsh.Source } else { $null }
            }
        }
        "import_module" {
            Import-Module ExchangeOnlineManagement -ErrorAction Stop
            return @{ imported = $true }
        }
        "connect_exchange" {
            $upn = $Arguments["user_principal_name"]
            if ([string]::IsNullOrWhiteSpace($upn)) {
                throw "user_principal_name is required."
            }
            Connect-ExchangeOnline -UserPrincipalName $upn -ShowBanner:$false -ErrorAction Stop
            return @{ connected = $true }
        }
        "get_connection_information" {
            $rows = @(Get-ConnectionInformation -ErrorAction Stop)
            if ($rows.Count -lt 1) {
                return @{ connections = @() }
            }
            $mapped = @()
            foreach ($row in $rows) {
                $mapped += @{
                    tenant_id = [string]$row.TenantId
                    user_principal_name = [string]$row.UserPrincipalName
                    connection_id = [string]$row.ConnectionId
                    state = [string]$row.State
                    token_expiry_utc = if ($row.TokenExpiryTimeUTC) { $row.TokenExpiryTimeUTC.ToString("o") } else { $null }
                }
            }
            return @{ connections = $mapped }
        }
        "disconnect_exchange" {
            Disconnect-ExchangeOnline -Confirm:$false -ErrorAction SilentlyContinue
            return @{ disconnected = $true }
        }
        "get_distribution_group" {
            $identity = $Arguments["identity"]
            if ([string]::IsNullOrWhiteSpace($identity)) {
                throw "identity is required."
            }
            $group = Get-DistributionGroup -Identity $identity -ErrorAction Stop
            $dynamic = $false
            if ($group.RecipientTypeDetails -match "Dynamic") {
                $dynamic = $true
            }
            $externalId = $null
            if ($group.ExternalDirectoryObjectId) {
                $externalId = [string]$group.ExternalDirectoryObjectId
            }
            $dirSynced = $false
            if ($group.IsDirSynced -eq $true) {
                $dirSynced = $true
            }
            return @{
                identity = [string]$group.Identity
                display_name = [string]$group.DisplayName
                primary_smtp_address = [string]$group.PrimarySmtpAddress
                recipient_type_details = [string]$group.RecipientTypeDetails
                is_dynamic = $dynamic
                external_directory_object_id = $externalId
                is_dir_synced = $dirSynced
            }
        }
        "get_distribution_group_members" {
            $identity = $Arguments["identity"]
            if ([string]::IsNullOrWhiteSpace($identity)) {
                throw "identity is required."
            }
            $members = @(Get-DistributionGroupMember -Identity $identity -ResultSize Unlimited -ErrorAction Stop)
            $mapped = @()
            foreach ($member in $members) {
                $mapped += @{
                    external_directory_object_id = if ($member.ExternalDirectoryObjectId) { [string]$member.ExternalDirectoryObjectId } else { $null }
                    primary_smtp_address = if ($member.PrimarySmtpAddress) { [string]$member.PrimarySmtpAddress } else { $null }
                    display_name = if ($member.DisplayName) { [string]$member.DisplayName } else { $null }
                }
            }
            return @{ members = $mapped }
        }
        "remove_distribution_group_member" {
            $groupIdentity = $Arguments["group_identity"]
            $memberIdentity = $Arguments["member_identity"]
            if ([string]::IsNullOrWhiteSpace($groupIdentity) -or [string]::IsNullOrWhiteSpace($memberIdentity)) {
                throw "group_identity and member_identity are required."
            }
            Remove-DistributionGroupMember `
                -Identity $groupIdentity `
                -Member $memberIdentity `
                -BypassSecurityGroupManagerCheck `
                -Confirm:$false `
                -ErrorAction Stop
            return @{ removed = $true }
        }
        "add_distribution_group_member" {
            $groupIdentity = $Arguments["group_identity"]
            $memberIdentity = $Arguments["member_identity"]
            if ([string]::IsNullOrWhiteSpace($groupIdentity) -or [string]::IsNullOrWhiteSpace($memberIdentity)) {
                throw "group_identity and member_identity are required."
            }
            Add-DistributionGroupMember `
                -Identity $groupIdentity `
                -Member $memberIdentity `
                -BypassSecurityGroupManagerCheck `
                -Confirm:$false `
                -ErrorAction Stop
            return @{ added = $true }
        }
        default {
            throw "Unknown operation."
        }
    }
}

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    if ([string]::IsNullOrWhiteSpace($line)) { continue }
    try {
        $request = $line | ConvertFrom-Json -ErrorAction Stop
    }
    catch {
        Fail-Request -RequestId "" -Code "protocol_error" -Message "Malformed JSON request."
        continue
    }
    $requestId = [string]$request.request_id
    $operation = [string]$request.operation
    $argsTable = @{}
    if ($null -ne $request.arguments) {
        foreach ($prop in $request.arguments.PSObject.Properties) {
            $argsTable[$prop.Name] = $prop.Value
        }
    }
    if ([string]::IsNullOrWhiteSpace($operation)) {
        Fail-Request -RequestId $requestId -Code "protocol_error" -Message "operation is required."
        continue
    }
    try {
        $result = Invoke-AllowedOperation -Operation $operation -Arguments $argsTable
        Ok-Request -RequestId $requestId -Result $result
    }
    catch {
        $message = $_.Exception.Message
        Fail-Request -RequestId $requestId -Code "operation_failed" -Message $message -Ambiguity $false
    }
}
