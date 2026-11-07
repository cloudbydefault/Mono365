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

function ConvertTo-DelegateSearchRow {
    param($Recipient)
    $externalId = $null
    if ($Recipient.ExternalDirectoryObjectId) {
        $externalId = [string]$Recipient.ExternalDirectoryObjectId
    }
    return @{
        exchange_identity = [string]$Recipient.Identity
        display_name = [string]$Recipient.DisplayName
        primary_smtp_address = if ($Recipient.PrimarySmtpAddress) { [string]$Recipient.PrimarySmtpAddress } else { $null }
        user_principal_name = $null
        external_directory_object_id = $externalId
        recipient_type_details = [string]$Recipient.RecipientTypeDetails
    }
}

function ConvertTo-DistributionGroupSearchRow {
    param($Group)
    $externalId = $null
    if ($Group.ExternalDirectoryObjectId) {
        $externalId = [string]$Group.ExternalDirectoryObjectId
    }
    $dirSynced = $false
    if ($Group.IsDirSynced -eq $true) {
        $dirSynced = $true
    }
    $dynamic = $false
    if ([string]$Group.RecipientTypeDetails -match "Dynamic") {
        $dynamic = $true
    }
    return @{
        exchange_identity = [string]$Group.Identity
        display_name = [string]$Group.DisplayName
        alias = if ($Group.Alias) { [string]$Group.Alias } else { $null }
        primary_smtp_address = if ($Group.PrimarySmtpAddress) { [string]$Group.PrimarySmtpAddress } else { $null }
        external_directory_object_id = $externalId
        recipient_type_details = [string]$Group.RecipientTypeDetails
        is_dir_synced = $dirSynced
        is_dynamic = $dynamic
    }
}

function Test-IsRecipientNotFoundError {
    param(
        [System.Management.Automation.ErrorRecord]$ErrorRecord
    )
    if ($null -eq $ErrorRecord) {
        return $false
    }
    $exception = $ErrorRecord.Exception
    while ($null -ne $exception) {
        $typeName = $exception.GetType().FullName
        if ($typeName -like "*ManagementObjectNotFound*") {
            return $true
        }
        $exception = $exception.InnerException
    }
    $errorId = [string]$ErrorRecord.FullyQualifiedErrorId
    if ($errorId -match "ManagementObjectNotFound") {
        return $true
    }
    $reason = [string]$ErrorRecord.CategoryInfo.Reason
    if ($reason -like "*ManagementObjectNotFound*") {
        return $true
    }
    return $false
}

function New-PermissionMutationResult {
    param(
        [hashtable]$Payload,
        [object[]]$Warnings
    )
    $messages = @()
    foreach ($item in @($Warnings)) {
        if ($null -eq $item) { continue }
        $text = [string]$item
        if (-not [string]::IsNullOrWhiteSpace($text)) {
            $messages += $text
        }
    }
    $result = @{ warnings = $messages }
    foreach ($key in $Payload.Keys) {
        $result[$key] = $Payload[$key]
    }
    return $result
}

function Convert-SendOnBehalfDelegateRow {
    param([object]$Delegate)
    $identity = [string]$Delegate
    $displayName = $null
    $smtp = $null
    $objectId = $null
    try {
        $recipient = Get-Recipient -Identity $identity -ErrorAction Stop
        $identity = [string]$recipient.Identity
        $displayName = [string]$recipient.DisplayName
        if ($recipient.PrimarySmtpAddress) {
            $smtp = [string]$recipient.PrimarySmtpAddress
        }
        if ($recipient.ExternalDirectoryObjectId) {
            $objectId = [string]$recipient.ExternalDirectoryObjectId
        }
    }
    catch {
        if (Test-IsRecipientNotFoundError -ErrorRecord $_) {
            return @{
                identity = $identity
                display_name = $null
                primary_smtp_address = $null
                external_directory_object_id = $null
            }
        }
        throw
    }
    return @{
        identity = $identity
        display_name = $displayName
        primary_smtp_address = $smtp
        external_directory_object_id = $objectId
    }
}

function Invoke-AllowedOperation {
    param(
        [string]$Operation,
        [hashtable]$Arguments
    )
    switch ($Operation) {
        "probe_environment" {
            $psMajor = $PSVersionTable.PSVersion.Major
            $powershell_available = ($psMajor -ge 7)
            $powershell_path = $null
            try {
                $powershell_path = (Get-Process -Id $PID).Path
            }
            catch {
                if ($PSVersionTable.PSEdition -eq 'Core') {
                    $powershell_path = $PSHome
                }
            }
            $module = Get-Module -ListAvailable -Name ExchangeOnlineManagement |
                Sort-Object Version -Descending |
                Select-Object -First 1
            $installed = $null -ne $module
            $version = if ($installed) { $module.Version.ToString() } else { $null }
            return @{
                powershell_available = $powershell_available
                module_installed     = $installed
                module_version       = $version
                powershell_path      = $powershell_path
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
                alias = if ($group.Alias) { [string]$group.Alias } else { $null }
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
        "list_shared_mailboxes" {
            $mailboxes = @(
                Get-EXOMailbox -RecipientTypeDetails SharedMailbox `
                    -Properties DisplayName, PrimarySmtpAddress, ExternalDirectoryObjectId, RecipientTypeDetails `
                    -ResultSize Unlimited `
                    -ErrorAction Stop
            )
            $mapped = @()
            foreach ($mailbox in $mailboxes) {
                if ([string]$mailbox.RecipientTypeDetails -ne "SharedMailbox") {
                    continue
                }
                $externalId = $null
                if ($mailbox.ExternalDirectoryObjectId) {
                    $externalId = [string]$mailbox.ExternalDirectoryObjectId
                }
                $mapped += @{
                    exchange_identity = [string]$mailbox.Identity
                    display_name = [string]$mailbox.DisplayName
                    primary_smtp_address = [string]$mailbox.PrimarySmtpAddress
                    external_directory_object_id = $externalId
                    recipient_type_details = [string]$mailbox.RecipientTypeDetails
                }
            }
            return @{ mailboxes = $mapped }
        }
        "get_recipient" {
            $identity = $Arguments["identity"]
            if ([string]::IsNullOrWhiteSpace($identity)) {
                throw "identity is required."
            }
            $recipient = Get-Recipient -Identity $identity -ErrorAction Stop
            $externalId = $null
            if ($recipient.ExternalDirectoryObjectId) {
                $externalId = [string]$recipient.ExternalDirectoryObjectId
            }
            return @{
                identity = [string]$recipient.Identity
                display_name = [string]$recipient.DisplayName
                primary_smtp_address = if ($recipient.PrimarySmtpAddress) { [string]$recipient.PrimarySmtpAddress } else { $null }
                external_directory_object_id = $externalId
                recipient_type_details = if ($recipient.RecipientTypeDetails) { [string]$recipient.RecipientTypeDetails } else { $null }
            }
        }
        "search_delegate_recipients" {
            $query = [string]$Arguments["query"]
            $query = $query.Trim()
            if ([string]::IsNullOrWhiteSpace($query)) {
                throw "query is required."
            }
            $limit = 25
            if ($null -ne $Arguments["limit"]) {
                $limit = [int]$Arguments["limit"]
            }
            if ($limit -lt 1) { $limit = 1 }
            if ($limit -gt 25) { $limit = 25 }
            $mapped = @()
            $recipientProperties = @(
                "Identity",
                "DisplayName",
                "Alias",
                "PrimarySmtpAddress",
                "ExternalDirectoryObjectId",
                "RecipientTypeDetails"
            )
            if ($query.Contains("@")) {
                try {
                    $recipient = Get-EXORecipient `
                        -Identity $query `
                        -Properties $recipientProperties `
                        -ErrorAction Stop
                }
                catch {
                    if (Test-IsRecipientNotFoundError -ErrorRecord $_) {
                        return @{ recipients = @() }
                    }
                    throw
                }
                if ([string]$recipient.RecipientTypeDetails -eq "UserMailbox") {
                    $mapped += ConvertTo-DelegateSearchRow -Recipient $recipient
                }
                return @{ recipients = $mapped }
            }
            $recipients = @(
                Get-EXORecipient `
                    -Anr $query `
                    -RecipientTypeDetails UserMailbox `
                    -ResultSize $limit `
                    -Properties $recipientProperties `
                    -ErrorAction Stop
            )
            foreach ($recipient in $recipients) {
                if ([string]$recipient.RecipientTypeDetails -ne "UserMailbox") {
                    continue
                }
                $mapped += ConvertTo-DelegateSearchRow -Recipient $recipient
            }
            return @{ recipients = $mapped }
        }
        "get_mailbox_full_access_permissions" {
            $identity = $Arguments["identity"]
            if ([string]::IsNullOrWhiteSpace($identity)) {
                throw "identity is required."
            }
            $permissions = @(Get-MailboxPermission -Identity $identity -ErrorAction Stop)
            $delegates = @()
            foreach ($permission in $permissions) {
                if ($permission.IsInherited -eq $true) { continue }
                $user = [string]$permission.User
                if ([string]::IsNullOrWhiteSpace($user)) { continue }
                if ($user -match "NT AUTHORITY\\SELF") { continue }
                if ($user -match "^S-1-5-") { continue }
                $rights = @($permission.AccessRights)
                if ($rights -notcontains "FullAccess") { continue }
                $delegates += @{
                    identity = $user
                    display_name = $null
                    primary_smtp_address = $null
                    external_directory_object_id = $null
                }
            }
            return @{ delegates = $delegates }
        }
        "get_recipient_send_as_permissions" {
            $identity = $Arguments["identity"]
            if ([string]::IsNullOrWhiteSpace($identity)) {
                throw "identity is required."
            }
            $permissions = @(Get-RecipientPermission -Identity $identity -ErrorAction Stop)
            $trustees = @()
            foreach ($permission in $permissions) {
                if ($permission.AccessRights -notcontains "SendAs") { continue }
                if ($permission.IsInherited -eq $true) { continue }
                $trustee = [string]$permission.Trustee
                if ([string]::IsNullOrWhiteSpace($trustee)) { continue }
                if ($trustee -match "NT AUTHORITY\\SELF") { continue }
                $trustees += @{
                    identity = $trustee
                    display_name = $null
                    primary_smtp_address = $null
                    external_directory_object_id = $null
                }
            }
            return @{ trustees = $trustees }
        }
        "get_mailbox_send_on_behalf_permissions" {
            $identity = $Arguments["identity"]
            if ([string]::IsNullOrWhiteSpace($identity)) {
                throw "identity is required."
            }
            $mailbox = Get-Mailbox -Identity $identity -ErrorAction Stop
            $delegates = @()
            if ($mailbox.GrantSendOnBehalfTo) {
                foreach ($delegate in @($mailbox.GrantSendOnBehalfTo)) {
                    if ([string]::IsNullOrWhiteSpace([string]$delegate)) { continue }
                    $delegates += @{
                        identity = [string]$delegate
                        display_name = $null
                        primary_smtp_address = $null
                        external_directory_object_id = $null
                    }
                }
            }
            return @{ delegates = $delegates }
        }
        "search_distribution_groups" {
            $query = [string]$Arguments["query"]
            if ([string]::IsNullOrWhiteSpace($query)) {
                throw "query is required."
            }
            $limit = 25
            if ($null -ne $Arguments["limit"]) {
                $limit = [int]$Arguments["limit"]
            }
            if ($limit -lt 1) { $limit = 1 }
            if ($limit -gt 25) { $limit = 25 }
            $mapped = @()
            if ($query.Contains("@")) {
                try {
                    $group = Get-DistributionGroup -Identity $query -ErrorAction Stop
                }
                catch {
                    if (Test-IsRecipientNotFoundError -ErrorRecord $_) {
                        return @{ groups = @() }
                    }
                    throw
                }
                $mapped += ConvertTo-DistributionGroupSearchRow -Group $group
                return @{ groups = $mapped }
            }
            $groups = @(
                Get-DistributionGroup `
                    -Anr $query `
                    -ResultSize $limit `
                    -ErrorAction Stop
            )
            foreach ($group in $groups) {
                $typeName = [string]$group.RecipientTypeDetails
                if (
                    $typeName -ne "MailUniversalDistributionGroup" -and
                    $typeName -ne "MailUniversalSecurityGroup"
                ) {
                    continue
                }
                $mapped += ConvertTo-DistributionGroupSearchRow -Group $group
                if ($mapped.Count -ge $limit) { break }
            }
            return @{ groups = $mapped }
        }
        "list_distribution_groups" {
            $groups = @(
                Get-DistributionGroup `
                    -ResultSize Unlimited `
                    -ErrorAction Stop
            )
            $mapped = @()
            foreach ($group in $groups) {
                $typeName = [string]$group.RecipientTypeDetails
                if (
                    $typeName -ne "MailUniversalDistributionGroup" -and
                    $typeName -ne "MailUniversalSecurityGroup"
                ) {
                    continue
                }
                $mapped += ConvertTo-DistributionGroupSearchRow -Group $group
            }
            return @{ groups = $mapped }
        }
        "verify_recipient_send_as_permission" {
            $identity = $Arguments["identity"]
            $trustee = $Arguments["trustee_identity"]
            if ([string]::IsNullOrWhiteSpace($identity) -or [string]::IsNullOrWhiteSpace($trustee)) {
                throw "identity and trustee_identity are required."
            }
            try {
                $permissions = @(
                    Get-RecipientPermission `
                        -Identity $identity `
                        -Trustee $trustee `
                        -ErrorAction Stop
                )
            }
            catch {
                if (Test-IsRecipientNotFoundError -ErrorRecord $_) {
                    return @{
                        granted = $false
                        identity = $identity
                        trustee_identity = $trustee
                    }
                }
                throw
            }
            $granted = $false
            foreach ($permission in $permissions) {
                if ($permission.AccessRights -notcontains "SendAs") { continue }
                if ($permission.IsInherited -eq $true) { continue }
                $granted = $true
            }
            return @{
                granted = $granted
                identity = $identity
                trustee_identity = $trustee
            }
        }
        "verify_distribution_group_send_on_behalf_delegate" {
            $identity = $Arguments["identity"]
            if ([string]::IsNullOrWhiteSpace($identity)) {
                throw "identity is required."
            }
            $group = Get-DistributionGroup -Identity $identity -ErrorAction Stop
            $delegates = @()
            if ($group.GrantSendOnBehalfTo) {
                foreach ($delegate in @($group.GrantSendOnBehalfTo)) {
                    if ([string]::IsNullOrWhiteSpace([string]$delegate)) { continue }
                    $delegates += Convert-SendOnBehalfDelegateRow -Delegate $delegate
                }
            }
            return @{ delegates = $delegates }
        }
        "get_distribution_group_send_on_behalf_permissions" {
            $identity = $Arguments["identity"]
            if ([string]::IsNullOrWhiteSpace($identity)) {
                throw "identity is required."
            }
            $group = Get-DistributionGroup -Identity $identity -ErrorAction Stop
            $delegates = @()
            if ($group.GrantSendOnBehalfTo) {
                foreach ($delegate in @($group.GrantSendOnBehalfTo)) {
                    $delegates += @{
                        identity = [string]$delegate
                        display_name = $null
                        primary_smtp_address = $null
                        external_directory_object_id = $null
                    }
                }
            }
            return @{ delegates = $delegates }
        }
        "grant_mailbox_full_access" {
            $mailboxIdentity = $Arguments["mailbox_identity"]
            $delegateIdentity = $Arguments["delegate_identity"]
            $autoMapping = $Arguments["auto_mapping"]
            if ([string]::IsNullOrWhiteSpace($mailboxIdentity) -or [string]::IsNullOrWhiteSpace($delegateIdentity)) {
                throw "mailbox_identity and delegate_identity are required."
            }
            $auto = $true
            if ($null -ne $autoMapping) {
                $auto = [bool]$autoMapping
            }
            $null = Add-MailboxPermission `
                -Identity $mailboxIdentity `
                -User $delegateIdentity `
                -AccessRights FullAccess `
                -InheritanceType All `
                -AutoMapping:$auto `
                -Confirm:$false `
                -ErrorAction Stop
            return @{ granted = $true }
        }
        "remove_mailbox_full_access" {
            $mailboxIdentity = $Arguments["mailbox_identity"]
            $delegateIdentity = $Arguments["delegate_identity"]
            if ([string]::IsNullOrWhiteSpace($mailboxIdentity) -or [string]::IsNullOrWhiteSpace($delegateIdentity)) {
                throw "mailbox_identity and delegate_identity are required."
            }
            $null = Remove-MailboxPermission `
                -Identity $mailboxIdentity `
                -User $delegateIdentity `
                -AccessRights FullAccess `
                -InheritanceType All `
                -Confirm:$false `
                -ErrorAction Stop
            return @{ removed = $true }
        }
        "grant_recipient_send_as" {
            $mailboxIdentity = $Arguments["mailbox_identity"]
            $delegateIdentity = $Arguments["delegate_identity"]
            if ([string]::IsNullOrWhiteSpace($mailboxIdentity) -or [string]::IsNullOrWhiteSpace($delegateIdentity)) {
                throw "mailbox_identity and delegate_identity are required."
            }
            $mutationWarnings = @()
            $null = Add-RecipientPermission `
                -Identity $mailboxIdentity `
                -Trustee $delegateIdentity `
                -AccessRights SendAs `
                -Confirm:$false `
                -ErrorAction Stop `
                -WarningVariable mutationWarnings `
                -WarningAction Continue
            return New-PermissionMutationResult @{
                granted = $true
                target_identity = $mailboxIdentity
                delegate_identity = $delegateIdentity
            } -Warnings $mutationWarnings
        }
        "remove_recipient_send_as" {
            $mailboxIdentity = $Arguments["mailbox_identity"]
            $delegateIdentity = $Arguments["delegate_identity"]
            if ([string]::IsNullOrWhiteSpace($mailboxIdentity) -or [string]::IsNullOrWhiteSpace($delegateIdentity)) {
                throw "mailbox_identity and delegate_identity are required."
            }
            $mutationWarnings = @()
            $null = Remove-RecipientPermission `
                -Identity $mailboxIdentity `
                -Trustee $delegateIdentity `
                -AccessRights SendAs `
                -Confirm:$false `
                -ErrorAction Stop `
                -WarningVariable mutationWarnings `
                -WarningAction Continue
            return New-PermissionMutationResult @{
                removed = $true
                target_identity = $mailboxIdentity
                delegate_identity = $delegateIdentity
            } -Warnings $mutationWarnings
        }
        "grant_mailbox_send_on_behalf" {
            $mailboxIdentity = $Arguments["mailbox_identity"]
            $delegateIdentity = $Arguments["delegate_identity"]
            if ([string]::IsNullOrWhiteSpace($mailboxIdentity) -or [string]::IsNullOrWhiteSpace($delegateIdentity)) {
                throw "mailbox_identity and delegate_identity are required."
            }
            $null = Set-Mailbox `
                -Identity $mailboxIdentity `
                -GrantSendOnBehalfTo @{Add=$delegateIdentity} `
                -ErrorAction Stop
            return @{ granted = $true }
        }
        "remove_mailbox_send_on_behalf" {
            $mailboxIdentity = $Arguments["mailbox_identity"]
            $delegateIdentity = $Arguments["delegate_identity"]
            if ([string]::IsNullOrWhiteSpace($mailboxIdentity) -or [string]::IsNullOrWhiteSpace($delegateIdentity)) {
                throw "mailbox_identity and delegate_identity are required."
            }
            $null = Set-Mailbox `
                -Identity $mailboxIdentity `
                -GrantSendOnBehalfTo @{Remove=$delegateIdentity} `
                -ErrorAction Stop
            return @{ removed = $true }
        }
        "grant_distribution_group_send_on_behalf" {
            $groupIdentity = $Arguments["group_identity"]
            $delegateIdentity = $Arguments["delegate_identity"]
            if ([string]::IsNullOrWhiteSpace($groupIdentity) -or [string]::IsNullOrWhiteSpace($delegateIdentity)) {
                throw "group_identity and delegate_identity are required."
            }
            $mutationWarnings = @()
            $null = Set-DistributionGroup `
                -Identity $groupIdentity `
                -GrantSendOnBehalfTo @{Add=$delegateIdentity} `
                -ErrorAction Stop `
                -WarningVariable mutationWarnings `
                -WarningAction Continue
            return New-PermissionMutationResult @{
                granted = $true
                target_identity = $groupIdentity
                delegate_identity = $delegateIdentity
            } -Warnings $mutationWarnings
        }
        "remove_distribution_group_send_on_behalf" {
            $groupIdentity = $Arguments["group_identity"]
            $delegateIdentity = $Arguments["delegate_identity"]
            if ([string]::IsNullOrWhiteSpace($groupIdentity) -or [string]::IsNullOrWhiteSpace($delegateIdentity)) {
                throw "group_identity and delegate_identity are required."
            }
            $mutationWarnings = @()
            $null = Set-DistributionGroup `
                -Identity $groupIdentity `
                -GrantSendOnBehalfTo @{Remove=$delegateIdentity} `
                -ErrorAction Stop `
                -WarningVariable mutationWarnings `
                -WarningAction Continue
            return New-PermissionMutationResult @{
                removed = $true
                target_identity = $groupIdentity
                delegate_identity = $delegateIdentity
            } -Warnings $mutationWarnings
        }
        default {
            throw "Unknown operation."
        }
    }
}

if ($env:MONO365_EXCHANGE_WORKER_SKIP_MAIN -eq "1") {
    return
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
