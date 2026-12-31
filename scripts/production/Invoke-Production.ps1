#requires -Version 7.0
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)]
    [ValidateSet('Upload', 'Audit', 'Stage', 'Backup', 'Cutover', 'Resume', 'Verify', 'Accept',
                 'Cleanup', 'Classic', 'RestoreBaseline')]
    [string]$Phase,
    [string]$Artifact,
    [string]$CredentialTarget = 'lhpoj.io.vn',
    [switch]$FunctionalTestsPassed,
    [switch]$AllowActiveContests,
    [switch]$AllowBeatBacklog,
    [switch]$AllowBackupInProgress,
    [switch]$AllowEarlyCutover
)

$ErrorActionPreference = 'Stop'
$productionHost = 'lhpoj.io.vn'
$remoteTools = '/home/lhpoj/deploy-tools/site-2027-01-01'
$sshArguments = @('-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', "lhpoj@$productionHost")
$privilegedPhases = @('Cutover', 'Resume', 'Verify', 'Accept', 'Cleanup', 'Classic', 'RestoreBaseline')

function Invoke-DeploymentProcess {
    param([string]$Program, [string[]]$ProcessArguments, [string]$StandardInput)
    $processInfo = [System.Diagnostics.ProcessStartInfo]::new()
    $processInfo.FileName = $Program
    foreach ($value in $ProcessArguments) { $processInfo.ArgumentList.Add($value) }
    $processInfo.UseShellExecute = $false
    $processInfo.CreateNoWindow = $true
    $processInfo.RedirectStandardInput = $true
    $processInfo.RedirectStandardOutput = $true
    $processInfo.RedirectStandardError = $true
    $process = [System.Diagnostics.Process]::new()
    $process.StartInfo = $processInfo
    try {
        [void]$process.Start()
        $outputTask = $process.StandardOutput.ReadToEndAsync()
        $errorTask = $process.StandardError.ReadToEndAsync()
        if ($null -ne $StandardInput) { $process.StandardInput.Write($StandardInput) }
        $process.StandardInput.Close()
        $process.WaitForExit()
        $outputText = $outputTask.GetAwaiter().GetResult()
        $errorText = $errorTask.GetAwaiter().GetResult()
        if ($outputText) { Write-Output $outputText }
        if ($errorText) { [Console]::Error.Write($errorText) }
        if ($process.ExitCode -ne 0) { throw "$Program failed with exit code $($process.ExitCode)." }
    }
    finally { $process.Dispose() }
}

function Get-DeploymentSudoPassword {
    param([string]$Target)
    if (-not $IsWindows) { throw 'Credential Manager access requires Windows.' }
    if (-not ('LhpojDeployment.Credentials' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace LhpojDeployment {
    public static class Credentials {
        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        public struct Credential {
            public UInt32 Flags;
            public UInt32 Type;
            public string TargetName;
            public string Comment;
            public System.Runtime.InteropServices.ComTypes.FILETIME LastWritten;
            public UInt32 CredentialBlobSize;
            public IntPtr CredentialBlob;
            public UInt32 Persist;
            public UInt32 AttributeCount;
            public IntPtr Attributes;
            public string TargetAlias;
            public string UserName;
        }
        [DllImport("advapi32.dll", EntryPoint = "CredReadW", CharSet = CharSet.Unicode,
                   ExactSpelling = true, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool Read(string target, UInt32 type, UInt32 flags, out IntPtr result);
        [DllImport("advapi32.dll", SetLastError = false)]
        public static extern void CredFree(IntPtr credential);
    }
}
'@
    }
    $pointer = [IntPtr]::Zero
    if (-not [LhpojDeployment.Credentials]::Read($Target, 1, 0, [ref]$pointer)) {
        throw "The designated Generic Credential '$Target' could not be read. No password was requested in chat."
    }
    try {
        $credential = [System.Runtime.InteropServices.Marshal]::PtrToStructure(
            $pointer, [type][LhpojDeployment.Credentials+Credential])
        if ($credential.UserName -and $credential.UserName -notin @('lhpoj', 'lhpoj@lhpoj.io.vn')) {
            throw 'The designated sudo credential must belong to the SSH account lhpoj.'
        }
        if ($credential.CredentialBlobSize -eq 0 -or $credential.CredentialBlobSize % 2 -ne 0) {
            throw 'Expected a nonempty UTF-16 Generic Credential password.'
        }
        return [System.Runtime.InteropServices.Marshal]::PtrToStringUni(
            $credential.CredentialBlob, $credential.CredentialBlobSize / 2)
    }
    finally { [LhpojDeployment.Credentials]::CredFree($pointer) }
}

if ($Phase -in @('Upload', 'Stage')) {
    if (-not $Artifact -or -not (Test-Path -LiteralPath $Artifact -PathType Leaf)) {
        throw 'Provide the local artifact file with -Artifact.'
    }
    $artifactPath = (Resolve-Path -LiteralPath $Artifact).Path
    $artifactHash = (Get-FileHash -LiteralPath $artifactPath -Algorithm SHA256).Hash.ToLowerInvariant()
}

if ($Phase -eq 'Upload') {
    if ($PSCmdlet.ShouldProcess($productionHost, 'Upload the approved scripts and artifact only')) {
        Invoke-DeploymentProcess ssh ($sshArguments + "install -d -m 700 $remoteTools")
        foreach ($file in @('deploy.py', 'restart.sh')) {
            Invoke-DeploymentProcess scp @('-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                (Join-Path $PSScriptRoot $file), "lhpoj@${productionHost}:$remoteTools/$file")
        }
        Invoke-DeploymentProcess scp @('-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            $artifactPath, "lhpoj@${productionHost}:$remoteTools/release.tar.gz")
        Invoke-DeploymentProcess ssh ($sshArguments + "chmod 700 $remoteTools/restart.sh; sha256sum $remoteTools/release.tar.gz")
        Write-Output "Expected artifact SHA256 $artifactHash"
    }
    return
}

$phaseName = $Phase.ToLowerInvariant()
if ($Phase -eq 'RestoreBaseline') { $phaseName = 'restore-baseline' }
$remoteCommand = "/usr/bin/python3 -B $remoteTools/deploy.py $phaseName"
if ($Phase -ne 'Audit') { $remoteCommand += ' --execute' }
if ($Phase -eq 'Stage') { $remoteCommand += " --artifact $remoteTools/release.tar.gz --sha256 $artifactHash" }
if ($FunctionalTestsPassed) { $remoteCommand += ' --functional-tests-passed' }
if ($AllowActiveContests) { $remoteCommand += ' --allow-active-contests' }
if ($AllowBeatBacklog) { $remoteCommand += ' --allow-beat-backlog' }
if ($AllowBackupInProgress) { $remoteCommand += ' --allow-backup-in-progress' }
if ($AllowEarlyCutover) { $remoteCommand += ' --allow-early-cutover' }

if ($PSCmdlet.ShouldProcess($productionHost, "Run the $Phase deployment phase")) {
    $password = $null
    try {
        if ($Phase -in $privilegedPhases) {
            $password = Get-DeploymentSudoPassword $CredentialTarget
            if ($password.Contains("`n") -or $password.Contains("`r")) {
                throw 'A newline cannot be sent as a sudo password.'
            }
            $remoteCommand = "sudo -S -p '' -- $remoteCommand"
            Invoke-DeploymentProcess ssh ($sshArguments + $remoteCommand) ($password + "`n")
        }
        else { Invoke-DeploymentProcess ssh ($sshArguments + $remoteCommand) }
    }
    finally { $password = $null }
}
