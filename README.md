# Hisense Air Conditioner Integration for Home Assistant

[![GitHub Release][releases-shield]][releases]
[![GitHub Activity][commits-shield]][commits]
[![License][license-shield]](LICENSE)
[![HACS][hacsbadge]][hacs]

This integration allows you to control Hisense smart home devices through Home Assistant using the ConnectLife cloud
service.

## Features

- 🌡️ **Climate Control**: Temperature, mode, fan speed and every swing direction reported by the model
- 💧 **Humidity Management**: Dehumidifier and humidifier control
- 🔥 **Water Heating**: Heat pump and water heater management
- 📊 **Real-time Monitoring**: Temperature, humidity, and energy consumption sensors
- 🏠 **Zone Control**: Multi-zone climate management for compatible systems
- ⚡ **Energy Tracking**: Daily consumption plus reported voltage and current values
- 🔧 **Fault Detection**: Persistent diagnostic fault entities (on while a fault is active)
- 🎛️ **Native Controls**: Switches, selects and buttons for every writable property reported by ConnectLife

## Supported Devices

| Device Type                   | Models         | Features                                  |
|-------------------------------|----------------|-------------------------------------------|
| **Split Air Conditioners**    | 009-199 series | Full climate control, energy monitoring   |
| **Window Air Conditioners**   | 008-399 series | Climate control, basic sensors            |
| **Portable Air Conditioners** | 006-299 series | Climate control, mobility features        |
| **Dehumidifiers**             | 007 series     | Humidity control, fan speed management    |
| **Heat Pumps**                | 035-699 series | Heating/cooling, water heating            |
| **Ducted Systems**            | Various        | Zone control, advanced climate management |

## Installation

### Prerequisites

- Home Assistant 2026.7.3 or later
- ConnectLife account with registered devices
- Active internet connection for cloud API access

### Method 1: HACS (Recommended)

1. Open HACS in your Home Assistant instance
2. Go to **Integrations**
3. Click the **Explore & Download Repositories** button
4. Search for "Hisense Air Conditioner"
5. Click **Download**
6. Restart Home Assistant

### Method 2: Manual Installation

1. Download the latest release from [GitHub releases][releases]
2. Extract the archive
3. Copy the `custom_components/hisense_ac_plugin` folder to your Home Assistant `custom_components` directory
4. Restart Home Assistant

## Configuration

### Restore an existing installation

If the web login reports **Invalid client** (611703) or token refresh returns HTTP 400,
update the integration, restart Home Assistant and open **Settings → Devices & services**.
Choose **Reauthenticate** on the existing Hisense entry. Enter the email and password
for the same ConnectLife account and leave **Use web OAuth** unchecked.

Keep the existing entry. Reauthentication replaces its credentials and reloads it.
The domain and entry unique ID remain `hisense_ac_plugin`. The integration keeps
device and entity identifiers derived from the original `deviceId` and `puid`.

### New installation

1. Open **Settings → Devices & services → Add integration → Hisense Air Conditioner**.
2. Enter your ConnectLife email and password. If necessary, sign in to the app first
   to accept updated terms and check that your devices appear there.
3. Submit the form and wait for device discovery.

Home Assistant saves the email and password in the config entry. Protect access
to your configuration directory and backups. Password login uses
[connectlife 0.15.0](https://pypi.org/project/connectlife/0.15.0/) for Gigya login,
JWT exchange, authorization and token renewal. It polls the European app gateway
every 30 seconds for status and sends commands there. This mode does not use WebSocket push.
The library renews tokens 90 seconds early and signs in again if refresh fails.

### Optional web OAuth

Leave the credentials blank and select **Use web OAuth** to use the original
browser flow and third-party API. The browser must reach Home Assistant at
`http://homeassistant.local:8123/auth/external/callback`. This option depends on
ConnectLife accepting the legacy client ID. Password login requires no callback.

## Usage

### Climate Control

The integration creates climate entities for each air conditioning unit:

```yaml
# Example automation
automation:
  - alias: "Cool down at night"
    trigger:
      platform: time
      at: "22:00:00"
    action:
      service: climate.set_temperature
      target:
        entity_id: climate.living_room_ac
      data:
        temperature: 24
        hvac_mode: cool
```

### Climate automations in 0.2.1

On supported units, `climate.set_temperature` sends the target even when the AC
is off. A temperature-only request leaves power and mode alone. An explicit
`hvac_mode` is applied first and can succeed even if the temperature write fails.
Some units reject temperature changes in specific modes.

Fan choices come from the model and stay visible across mode changes. Dry mode
blocks fan writes and fan-only mode blocks automatic speed.

ACs reporting both indoor and panel temperatures at setup get a separate
**Panel Temperature** sensor. Both sensors assume °C. The existing indoor sensor
still prefers `f_temp_in` and falls back to `t_temp_in`. If either reading is missing
at startup, the panel entity may stay unavailable until you reload the integration
with both readings present. **Health Mode** controls air purification on units
reporting binary `t_purify` support.

Local logo and icon files come from [ConnectLife PR #47](https://github.com/Connectlife-LLC/HomeAssistantPlugin/pull/47).

### Energy Monitoring

Energy consumption sensors are created automatically:

- `sensor.{device_name}_daily_energy`: Daily energy consumption (kWh)
- `sensor.{device_name}_current`: Reported electrical current (mA), when supported
- `sensor.{device_name}_voltage`: Reported supply voltage (V), when supported
- `sensor.{device_name}_estimated_power`: Estimated active power (W), calibrated from cloud energy data
- `sensor.{device_name}_estimated_power_confidence`: Confidence in that estimate (%)
- `sensor.{device_name}_last_connectlife_update`: Last status received from ConnectLife
- `binary_sensor.{device_name}_electrical_data_available`: Whether voltage and current are available

ConnectLife capabilities differ by model. The integration creates native selects for
sleep level and temperature unit, a refresh button, and switches such as Eco
only when the API reports the matching writable property. Horizontal swing is exposed
only for models that report a horizontal-swing property.
For 009-128 units, separate Display On and Display Off buttons control the write-only
LED display command; its state cannot be read back from ConnectLife.
**Silent commands** (integration options, off by default) sends `t_beep=0` with each Home Assistant
command to the devices you select. Only devices whose API capability list includes a beep-off value
are listed. If a silent command fails, it is sent again without the beep setting. A device may still
beep, and the remote and ConnectLife app are not affected.
Opaque internal Q values and unreported power fields are intentionally not exposed.
Estimated power uses voltage, current and a power factor learned from the cloud energy total;
it is an estimate, not a substitute for a certified meter. Confidence reaches 100% after
12 valid energy-calibration samples. The learned factor and samples survive integration
reloads and Home Assistant restarts.

### Zone Control

For multi-zone systems, individual zone switches are created:

- `switch.{device_name}_zone_1`: Zone 1 control
- `switch.{device_name}_zone_2`: Zone 2 control

## Entity Types

| Platform         | Description                   | Example Entities                   |
|------------------|-------------------------------|------------------------------------|
| **Climate**      | AC units, heat pumps          | `climate.living_room_ac`           |
| **Sensor**       | Temperature, humidity, energy, electrical values | `sensor.bedroom_temperature` |
| **Binary Sensor**| Persistent diagnostic faults   | `binary_sensor.indoor_sensor_fault`|
| **Switch**       | Zones, special functions      | `switch.turbo_mode`                |
| **Number**       | Target values, settings       | `number.display_brightness`        |
| **Select**       | Sleep level, temperature unit | `select.ac_sleep_level`            |
| **Button**       | Refresh and LED display commands | `button.ac_display_off`         |
| **Humidifier**   | Dehumidifier control          | `humidifier.basement_dehumidifier` |
| **Water Heater** | Hot water systems             | `water_heater.main_unit`           |

## Troubleshooting

### Common Issues

#### Authentication Failed

**Symptom**: Login fails or shows "Invalid credentials"

**Solution**:

- Verify your ConnectLife username and password
- Ensure 2FA is disabled temporarily during setup
- Try logging into the ConnectLife app to verify credentials

#### Device Not Found

**Symptom**: No devices appear after setup

**Solution**:

- Verify devices are online in the ConnectLife app
- Check internet connectivity
- Restart the integration from **Settings** → **Devices & Services**

#### OAuth2 Redirect Error

**Symptom**: "Page not found" after login

**Solution**:

- Check that homeassistant.local resolves to the Home Assistant server
- Restart your browser
- Disable VPN/proxy services

#### Connection Timeout

**Symptom**: Integration shows "Unavailable" status

**Solution**:

- Check Home Assistant logs for specific error messages
- Verify ConnectLife service status
- Restart Home Assistant

### Debug Logging

To enable debug logging, add this to your `configuration.yaml`:

```yaml
logger:
  default: warning
  logs:
    custom_components.hisense_ac_plugin: debug
```

### Getting Help

1. Check the [Troubleshooting Wiki][wiki]
2. Search existing [GitHub Issues][issues]
3. Create a new issue with:
    - Home Assistant version
    - Integration version
    - Device model
    - Error logs (with sensitive data removed)

### Development Setup

```bash
git clone https://github.com/giuseppe99barchetta/ConnectLife-HA.git
cd ConnectLife-HA
# Set up your development environment
```

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## Disclaimer

This integration is not officially affiliated with Hisense. It uses the ConnectLife cloud API for device communication.
Use at your own risk.

## Support

- ⭐ Star this repository if you find it useful
- 🐛 Report bugs via [GitHub Issues][issues]
- 💡 Request features via [GitHub Discussions][discussions]

---

**Made with ❤️ for the Home Assistant community**

[releases-shield]: https://img.shields.io/github/release/giuseppe99barchetta/HomeAssistantPlugin.svg?style=for-the-badge

[releases]: https://github.com/giuseppe99barchetta/HomeAssistantPlugin/releases

[commits-shield]: https://img.shields.io/github/commit-activity/y/giuseppe99barchetta/HomeAssistantPlugin.svg?style=for-the-badge

[commits]: https://github.com/giuseppe99barchetta/HomeAssistantPlugin/commits/main

[license-shield]: https://img.shields.io/github/license/giuseppe99barchetta/HomeAssistantPlugin.svg?style=for-the-badge

[hacsbadge]: https://img.shields.io/badge/HACS-Custom-orange.svg?style=for-the-badge

[hacs]: https://github.com/hacs/integration

[issues]: https://github.com/giuseppe99barchetta/HomeAssistantPlugin/issues

[discussions]: https://github.com/giuseppe99barchetta/HomeAssistantPlugin/discussions

[wiki]: https://github.com/giuseppe99barchetta/HomeAssistantPlugin/wiki
