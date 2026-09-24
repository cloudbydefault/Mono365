"""Known current operational report families."""

USER_PROPERTIES = "Entra_Users_Properties"
USER_ACTIVITY = "Entra_Users_Activity"
USER_AUTHENTICATION_METHODS = "Entra_Users_AuthenticationMethods"
USER_AUTHENTICATION_METHODS_HYBRID = "Entra_Users_AuthenticationMethods_Hybrid"
USER_MEMBERSHIPS = "Entra_Group_User_Memberships"
GROUP_DEPENDENCIES = "Entra_Groups_Dependencies"
ACCESS_PACKAGES = "Entra_Access_Packages"
ACCESS_PACKAGE_ASSIGNMENTS = "Entra_AccessPackage_User_Assignments"
ROLE_ASSIGNMENTS = "Entra_Role_Assignments"

MANAGED_DEVICES = "Intune_ManagedDevices_Compliance"
AUTOPILOT_DEVICES = "Intune_Devices_Autopilot"
IOS_DEVICES = "Intune_iOS_Devices"
IOS_DEVICES_REPORT = "Intune_iOS_Devices_Report"
ANDROID_DEVICES = "Intune_Android_Devices"
ANDROID_DEVICES_REPORT = "Intune_Android_Devices_Report"

SHARED_MAILBOXES = "Exchange_SharedMailboxes"

USER_FAMILIES = (
    USER_PROPERTIES,
    USER_ACTIVITY,
    USER_AUTHENTICATION_METHODS,
    USER_AUTHENTICATION_METHODS_HYBRID,
    USER_MEMBERSHIPS,
    ACCESS_PACKAGES,
    ACCESS_PACKAGE_ASSIGNMENTS,
    ROLE_ASSIGNMENTS,
)

DEVICE_FAMILIES = (
    MANAGED_DEVICES,
    AUTOPILOT_DEVICES,
    IOS_DEVICES,
    IOS_DEVICES_REPORT,
    ANDROID_DEVICES,
    ANDROID_DEVICES_REPORT,
)
