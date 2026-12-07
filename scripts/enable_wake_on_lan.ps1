# Turns on everything Windows-side that Wake-on-LAN needs (run as admin via
# ENABLE_WAKE_ON_LAN.cmd). The BIOS setting still has to be enabled by hand.
$ErrorActionPreference = "Continue"
Write-Host "`n=== JARVIS: enabling Wake-on-LAN ===`n"

$adapters = Get-NetAdapter -Physical | Where-Object { $_.MediaType -eq "802.3" }
if (-not $adapters) { Write-Host "No wired Ethernet adapter found." -ForegroundColor Red }
foreach ($a in $adapters) {
    Write-Host "Adapter: $($a.Name) -- $($a.InterfaceDescription) -- MAC $($a.MacAddress) -- $($a.Status)"
    try {
        Set-NetAdapterPowerManagement -Name $a.Name -WakeOnMagicPacket Enabled -ErrorAction Stop
        Write-Host "  [ok] Wake on magic packet (power management)" -ForegroundColor Green
    } catch { Write-Host "  [--] Power management: $($_.Exception.Message)" -ForegroundColor Yellow }
    $props = Get-NetAdapterAdvancedProperty -Name $a.Name -ErrorAction SilentlyContinue
    foreach ($p in $props) {
        $n = $p.DisplayName
        if ($n -match "Wake on Magic Packet|Shutdown Wake.?(On|Up).?Lan|Wake on LAN|WOL & Shutdown|Wake From Shutdown") {
            $target = ($p.ValidDisplayValues | Where-Object { $_ -match "^(Enabled|On)$" } | Select-Object -First 1)
            if ($target) {
                Set-NetAdapterAdvancedProperty -Name $a.Name -DisplayName $n -DisplayValue $target -ErrorAction SilentlyContinue
                Write-Host "  [ok] $n -> $target" -ForegroundColor Green
            }
        }
        if ($n -match "Energy.?Efficient Ethernet|Green Ethernet|Power Saving Mode") {
            $off = ($p.ValidDisplayValues | Where-Object { $_ -match "^(Disabled|Off)$" } | Select-Object -First 1)
            if ($off) {
                Set-NetAdapterAdvancedProperty -Name $a.Name -DisplayName $n -DisplayValue $off -ErrorAction SilentlyContinue
                Write-Host "  [ok] $n -> $off (can block wake from shutdown)" -ForegroundColor Green
            }
        }
    }
    powercfg /deviceenablewake "$($a.InterfaceDescription)" 2>$null | Out-Null
}

# Fast Startup leaves the network card unpowered after "Shut down" on many PCs.
try {
    Set-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power" -Name HiberbootEnabled -Value 0 -Type DWord -ErrorAction Stop
    Write-Host "`n[ok] Fast Startup turned off" -ForegroundColor Green
} catch { Write-Host "`n[--] Couldn't turn off Fast Startup: $($_.Exception.Message)" -ForegroundColor Yellow }

$board = Get-CimInstance Win32_BaseBoard
$bios = Get-CimInstance Win32_BIOS
Write-Host "`nMotherboard: $($board.Manufacturer) $($board.Product)   BIOS: $($bios.SMBIOSBIOSVersion)"
Write-Host @"

LAST STEP (by hand, in the BIOS): restart, press DEL or F2 at the logo, and set
  - Wake on LAN / Power On By PCI-E / Resume by PCI-E Device  -> Enabled
  - ErP / ErP Ready / Deep Sleep                              -> Disabled
Save (usually F10). Then shut down normally and send /wake to the bot.
"@
Read-Host "`nPress Enter to close"
