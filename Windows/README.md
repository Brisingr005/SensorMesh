# Windows demonstration

Use WINDOWS_DEMO_COMMANDS.txt one numbered block at a time.
windows_commands.ps1 provides the earlier reusable Scan/Read/Override/Reset actions.
The scripts use the last known bait address; confirm it in COM7 Serial Monitor.
Pi runtime root: /home/aakanksh05/Desktop/SensorMesh.

To deploy current Pi code from Windows PowerShell:

```powershell
Set-Location 'P:\Desktop\IoT\SensorMesh'
scp .\Pi\pi_receiver.py .\Pi\pi_alert_engine.py .\Pi\detector_rules.json .\Pi\test_alert_engine.py aakanksh05@10.81.232.111:~/Desktop/SensorMesh/
```

Existing Pi credentials are already installed; avoid overwriting them unnecessarily.
