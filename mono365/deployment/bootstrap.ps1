# One-shot administrative Graph bootstrap for the Mono365 Deployment Assistant.
# Not the runtime Mono365 Graph session. Tokens stay in this process only.

param(
    [Parameter(Mandatory = $true)]
    [string]$RequestPath,
    [Parameter(Mandatory = $true)]
    [string]$ResultPath
)

$ErrorActionPreference = 'Stop'
$script:Disconnected = $false

function Write-Mono365Result {
    param([hashtable]$Payload)
    $Payload['disconnected'] = [bool]$script:Disconnected
    $json = $Payload | ConvertTo-Json -Depth 12 -Compress
    [System.IO.File]::WriteAllText(
        $ResultPath,
        $json,
        [System.Text.UTF8Encoding]::new($false)
    )
}

function Disconnect-Mono365Bootstrap {
    try {
        Disconnect-MgGraph -ErrorAction SilentlyContinue | Out-Null
    } catch {
    }
    $script:Disconnected = $true
}

function Get-GraphStatusCode {
    param($ErrorRecord)
    try {
        $response = $ErrorRecord.Exception.Response
        if ($null -ne $response -and $null -ne $response.StatusCode) {
            return [int]$response.StatusCode
        }
    } catch {
    }
    $text = [string]$ErrorRecord.Exception.Message
    if ($text -match '\b(401)\b') { return 401 }
    if ($text -match '\b(403)\b') { return 403 }
    if ($text -match '\b(404)\b') { return 404 }
    return 0
}

function Invoke-Mono365Graph {
    param(
        [Parameter(Mandatory = $true)][string]$Method,
        [Parameter(Mandatory = $true)][string]$Uri,
        $Body = $null
    )
    if ($null -ne $Body) {
        return Invoke-MgGraphRequest -Method $Method -Uri $Uri -Body $Body
    }
    return Invoke-MgGraphRequest -Method $Method -Uri $Uri
}

function Convert-ToHashtable {
    param($Value)
    if ($null -eq $Value) { return $null }
    if ($Value -is [hashtable]) { return $Value }
    $json = $Value | ConvertTo-Json -Depth 12 -Compress
    return $json | ConvertFrom-Json -AsHashtable
}

function Get-FirstValue {
    param($Payload)
    if ($null -eq $Payload) { return $null }
    $map = Convert-ToHashtable $Payload
    if ($map -is [hashtable] -and $map.ContainsKey('value')) {
        $items = @($map['value'])
        if ($items.Count -gt 0) { return $items[0] }
        return $null
    }
    return $map
}

function Get-ValueList {
    param($Payload)
    if ($null -eq $Payload) { return @() }
    $map = Convert-ToHashtable $Payload
    if ($map -is [hashtable] -and $map.ContainsKey('value')) {
        return @($map['value'])
    }
    return @()
}

function Convert-ResourceAccess {
    param($Application)
    $entries = @()
    if ($null -eq $Application) { return $entries }
    $app = Convert-ToHashtable $Application
    foreach ($entry in @($app['requiredResourceAccess'])) {
        $item = Convert-ToHashtable $entry
        $access = @()
        foreach ($ra in @($item['resourceAccess'])) {
            $raMap = Convert-ToHashtable $ra
            $access += @{
                id   = [string]$raMap['id']
                type = [string]$raMap['type']
            }
        }
        $entries += @{
            resourceAppId    = [string]$item['resourceAppId']
            resourceAccess   = $access
        }
    }
    return $entries
}

function Convert-Application {
    param($Application)
    if ($null -eq $Application) { return $null }
    $app = Convert-ToHashtable $Application
    $publicClient = Convert-ToHashtable $app['publicClient']
    $uris = @()
    if ($null -ne $publicClient) {
        foreach ($uri in @($publicClient['redirectUris'])) {
            if ($null -ne $uri -and [string]$uri) { $uris += [string]$uri }
        }
    }
    $fallback = $null
    if ($app.ContainsKey('isFallbackPublicClient')) {
        $fallback = [bool]$app['isFallbackPublicClient']
    }
    return @{
        object_id                   = [string]$app['id']
        app_id                      = [string]$app['appId']
        display_name                = [string]$app['displayName']
        required_resource_access    = @(Convert-ResourceAccess $app)
        public_client_redirect_uris = $uris
        is_fallback_public_client   = $fallback
        sign_in_audience            = [string]$app['signInAudience']
    }
}

function Convert-ServicePrincipal {
    param($Principal)
    if ($null -eq $Principal) { return $null }
    $sp = Convert-ToHashtable $Principal
    return @{
        object_id    = [string]$sp['id']
        app_id       = [string]$sp['appId']
        display_name = [string]$sp['displayName']
    }
}

function Convert-ScopeCatalog {
    param($Principal)
    $scopes = @()
    if ($null -eq $Principal) { return $scopes }
    $sp = Convert-ToHashtable $Principal
    foreach ($scope in @($sp['oauth2PermissionScopes'])) {
        $item = Convert-ToHashtable $scope
        if ($null -eq $item) { continue }
        $value = [string]$item['value']
        if (-not $value) { continue }
        $scopes += @{
            id    = [string]$item['id']
            value = $value
        }
    }
    return $scopes
}

function Convert-AppRoleCatalog {
    param($Principal)
    $roles = @()
    if ($null -eq $Principal) { return $roles }
    $sp = Convert-ToHashtable $Principal
    foreach ($role in @($sp['appRoles'])) {
        $item = Convert-ToHashtable $role
        if ($null -eq $item) { continue }
        $value = [string]$item['value']
        if (-not $value) { continue }
        $roles += @{
            id    = [string]$item['id']
            value = $value
        }
    }
    return $roles
}

function Convert-AppRoleAssignments {
    param($Payload)
    $assignments = @()
    foreach ($row in @(Get-ValueList $Payload)) {
        $item = Convert-ToHashtable $row
        $assignments += @{
            object_id    = [string]$item['id']
            principal_id = [string]$item['principalId']
            resource_id  = [string]$item['resourceId']
            app_role_id  = [string]$item['appRoleId']
        }
    }
    return $assignments
}

function Get-AppRoleAssignments {
    param([string]$ServicePrincipalObjectId)
    $uri = "https://graph.microsoft.com/v1.0/servicePrincipals/$ServicePrincipalObjectId/appRoleAssignedTo"
    return Invoke-Mono365Graph -Method GET -Uri $uri
}

function Convert-Grants {
    param($Payload)
    $grants = @()
    foreach ($grant in @(Get-ValueList $Payload)) {
        $item = Convert-ToHashtable $grant
        $grants += @{
            object_id     = [string]$item['id']
            client_id     = [string]$item['clientId']
            resource_id   = [string]$item['resourceId']
            consent_type  = [string]$item['consentType']
            scope         = [string]$item['scope']
        }
    }
    return $grants
}

function Get-ApplicationByAppId {
    param([string]$AppId)
    $filter = "appId eq '$AppId'"
    $uri = "https://graph.microsoft.com/v1.0/applications?`$filter=$filter&`$select=id,appId,displayName,requiredResourceAccess,publicClient,isFallbackPublicClient,signInAudience"
    return Get-FirstValue (Invoke-Mono365Graph -Method GET -Uri $uri)
}

function Get-ServicePrincipalByAppId {
    param([string]$AppId, [string]$Select)
    $filter = "appId eq '$AppId'"
    $uri = "https://graph.microsoft.com/v1.0/servicePrincipals?`$filter=$filter&`$select=$Select"
    return Get-FirstValue (Invoke-Mono365Graph -Method GET -Uri $uri)
}

function Get-PermissionGrants {
    param([string]$ClientObjectId)
    $filter = "clientId eq '$ClientObjectId' and consentType eq 'AllPrincipals'"
    $uri = "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?`$filter=$filter"
    return Invoke-Mono365Graph -Method GET -Uri $uri
}

$GRAPH_APP_ID = '00000003-0000-0000-c000-000000000000'
$result = @{
    ok                      = $false
    operation               = ''
    authenticated_tenant_id = ''
    account                 = ''
    blocked                 = $false
    block_reason            = $null
    http_status             = $null
    error_code              = $null
    error_message           = $null
    write_acknowledged      = $false
    created_service_principal = $false
}

try {
    $requestJson = [System.IO.File]::ReadAllText($RequestPath, [System.Text.UTF8Encoding]::new($false))
    $request = $requestJson | ConvertFrom-Json -AsHashtable
    $operation = [string]$request['operation']
    $expectedTenant = [string]$request['expected_tenant_id']
    $clientId = [string]$request['client_id']
    $result['operation'] = $operation

    Import-Module Microsoft.Graph.Authentication

    $bootstrapScopes = @($request['bootstrap_scopes'])
    if ($bootstrapScopes.Count -eq 0) {
        throw 'Deployment Assistant bootstrap_scopes are required.'
    }

    Connect-MgGraph `
        -Scopes $bootstrapScopes `
        -ContextScope Process `
        -NoWelcome

    $context = Get-MgContext
    $authenticatedTenant = [string]$context.TenantId
    $result['authenticated_tenant_id'] = $authenticatedTenant
    $result['account'] = [string]$context.Account

    if ($authenticatedTenant.ToLowerInvariant() -ne $expectedTenant.ToLowerInvariant()) {
        $result['blocked'] = $true
        $result['block_reason'] = 'wrong_tenant'
        $result['ok'] = $true
        return
    }

    if ($operation -eq 'inspect') {
        $application = Get-ApplicationByAppId -AppId $clientId
        $graphSp = Get-ServicePrincipalByAppId -AppId $GRAPH_APP_ID -Select 'id,appId,displayName,oauth2PermissionScopes,appRoles'
        $appSp = Get-ServicePrincipalByAppId -AppId $clientId -Select 'id,appId,displayName'
        $grants = @()
        $appRoleAssignments = @()
        if ($null -ne $appSp) {
            $spMap = Convert-ToHashtable $appSp
            $grants = Convert-Grants (Get-PermissionGrants -ClientObjectId ([string]$spMap['id']))
            $appRoleAssignments = Convert-AppRoleAssignments (Get-AppRoleAssignments -ServicePrincipalObjectId ([string]$spMap['id']))
        }
        $result['application'] = Convert-Application $application
        $result['graph_service_principal'] = Convert-ServicePrincipal $graphSp
        $result['graph_scope_catalog'] = @(Convert-ScopeCatalog $graphSp)
        $result['graph_app_role_catalog'] = @(Convert-AppRoleCatalog $graphSp)
        $result['service_principal'] = Convert-ServicePrincipal $appSp
        $result['permission_grants'] = $grants
        $result['app_role_assignments'] = $appRoleAssignments
        $result['ok'] = $true
        return
    }

    if ($operation -eq 'configure_permissions') {
        $objectId = [string]$request['application_object_id']
        $body = @{}
        if ($request.ContainsKey('required_resource_access') -and $null -ne $request['required_resource_access']) {
            $rra = @()
            foreach ($entry in @($request['required_resource_access'])) {
                $item = Convert-ToHashtable $entry
                $access = @()
                foreach ($ra in @($item['resourceAccess'])) {
                    $raMap = Convert-ToHashtable $ra
                    $access += @{
                        id   = [string]$raMap['id']
                        type = [string]$raMap['type']
                    }
                }
                $rra += @{
                    resourceAppId  = [string]$item['resourceAppId']
                    resourceAccess = $access
                }
            }
            $body['requiredResourceAccess'] = $rra
        }
        if ($request.ContainsKey('public_client_redirect_uris') -and $null -ne $request['public_client_redirect_uris']) {
            $body['publicClient'] = @{
                redirectUris = @($request['public_client_redirect_uris'])
            }
        }
        if ($request.ContainsKey('is_fallback_public_client') -and $null -ne $request['is_fallback_public_client']) {
            $body['isFallbackPublicClient'] = [bool]$request['is_fallback_public_client']
        }
        $uri = "https://graph.microsoft.com/v1.0/applications/$objectId"
        Invoke-Mono365Graph -Method PATCH -Uri $uri -Body $body | Out-Null
        $result['write_acknowledged'] = $true
        $application = Get-ApplicationByAppId -AppId $clientId
        $result['application'] = Convert-Application $application
        $result['ok'] = $true
        return
    }

    if ($operation -eq 'grant_consent') {
        $graphSpId = [string]$request['graph_service_principal_id']
        $mergedScope = [string]$request['scope']
        $existingGrantId = $null
        if ($request.ContainsKey('existing_grant_id') -and $null -ne $request['existing_grant_id'] -and [string]$request['existing_grant_id']) {
            $existingGrantId = [string]$request['existing_grant_id']
        }
        $appSp = Get-ServicePrincipalByAppId -AppId $clientId -Select 'id,appId,displayName'
        if ($null -eq $appSp) {
            $created = Invoke-Mono365Graph -Method POST -Uri 'https://graph.microsoft.com/v1.0/servicePrincipals' -Body @{ appId = $clientId }
            $appSp = $created
            $result['created_service_principal'] = $true
        }
        $sp = Convert-ToHashtable $appSp
        $spId = [string]$sp['id']
        $result['service_principal'] = Convert-ServicePrincipal $appSp
        if ($null -eq $existingGrantId) {
            $grantBody = @{
                clientId    = $spId
                consentType = 'AllPrincipals'
                resourceId  = $graphSpId
                scope       = $mergedScope
            }
            Invoke-Mono365Graph -Method POST -Uri 'https://graph.microsoft.com/v1.0/oauth2PermissionGrants' -Body $grantBody | Out-Null
        } else {
            Invoke-Mono365Graph -Method PATCH -Uri "https://graph.microsoft.com/v1.0/oauth2PermissionGrants/$existingGrantId" -Body @{ scope = $mergedScope } | Out-Null
        }
        $result['write_acknowledged'] = $true
        $result['permission_grants'] = @(Convert-Grants (Get-PermissionGrants -ClientObjectId $spId))
        $result['ok'] = $true
        return
    }

    if ($operation -eq 'grant_app_role') {
        $graphSpId = [string]$request['graph_service_principal_id']
        $appRoleId = [string]$request['app_role_id']
        $appSp = Get-ServicePrincipalByAppId -AppId $clientId -Select 'id,appId,displayName'
        if ($null -eq $appSp) {
            $created = Invoke-Mono365Graph -Method POST -Uri 'https://graph.microsoft.com/v1.0/servicePrincipals' -Body @{ appId = $clientId }
            $appSp = $created
            $result['created_service_principal'] = $true
        }
        $sp = Convert-ToHashtable $appSp
        $spId = [string]$sp['id']
        $result['service_principal'] = Convert-ServicePrincipal $appSp
        $assignBody = @{
            principalId = $spId
            resourceId  = $graphSpId
            appRoleId   = $appRoleId
        }
        Invoke-Mono365Graph -Method POST -Uri "https://graph.microsoft.com/v1.0/servicePrincipals/$graphSpId/appRoleAssignedTo" -Body $assignBody | Out-Null
        $result['write_acknowledged'] = $true
        $result['app_role_assignments'] = @(Convert-AppRoleAssignments (Get-AppRoleAssignments -ServicePrincipalObjectId $spId))
        $result['ok'] = $true
        return
    }

    $result['error_code'] = 'unknown_operation'
    $result['error_message'] = "Unknown Deployment Assistant operation: $operation"
} catch {
    $status = Get-GraphStatusCode $_
    $result['http_status'] = $status
    $result['ok'] = $false
    if ($status -eq 403) {
        $result['error_code'] = 'forbidden'
    } elseif ($status -eq 404) {
        $result['error_code'] = 'not_found'
    } else {
        $result['error_code'] = 'graph_error'
    }
    $result['error_message'] = [string]$_.Exception.Message
} finally {
    Disconnect-Mono365Bootstrap
    Write-Mono365Result -Payload $result
}
