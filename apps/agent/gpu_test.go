package main

import "testing"

func TestNVIDIAUnsupportedMetricsAndMIGAreNotCapacity(t *testing.T) {
	const fixture = "GPU-full, Device, 8192, 1024, 7168, 12, 43, 55.4, Disabled\n" +
		"GPU-mig, MIG parent, 81920, 0, 81920, [N/A], 37, N/A, Enabled\n"
	devices := nvidiaDevices(fixture, 100)
	if len(devices) != 2 || devices[0].FreeMiB == nil || *devices[0].FreeMiB != 7168 {
		t.Fatalf("dedicated capacity not parsed: %+v", devices)
	}
	if devices[1].FreeMiB != nil || devices[1].Utilization != nil || devices[1].PowerWatts != nil {
		t.Fatal("MIG or unsupported telemetry was reported as schedulable capacity")
	}
	processes := nvidiaProcesses(gpuRows("GPU-full, 100, fixture, 128\nGPU-other, 200, ignored, 64\n", 4), "GPU-full")
	if len(processes) != 1 || processes[0].PID != 100 {
		t.Fatal("compute processes were not scoped to the proper GPU")
	}
}

func TestAppleInventoryHasNoDedicatedMemory(t *testing.T) {
	fixture := []byte(`{"SPDisplaysDataType":[{"_name":"Apple test device","spdisplays_vendor":"sppci_vendor_Apple","sppci_cores":"10"}]}`)
	inventory := appleGPU(fixture, 100)
	if len(inventory) != 1 || inventory[0].MemoryKind != "unified" || inventory[0].FreeMiB != nil {
		t.Fatalf("Apple fixture reported dedicated VRAM: %+v", inventory)
	}
}

func TestROCmDevicesParsing(t *testing.T) {
	fixture := []byte(`{
		"card0": {
			"Card Series": "Radeon RX 7900 XTX",
			"VRAM Total Memory (B)": "25769803776",
			"VRAM Total Used Memory (B)": "4294967296",
			"GPU use (%)": "42",
			"Temperature (Sensor edge) (C)": "63.5",
			"Average Graphics Package Power (W)": "215.2"
		}
	}`)
	devices := rocmDevices(fixture, 200)
	if len(devices) != 1 {
		t.Fatalf("expected 1 ROCm device, got %+v", devices)
	}
	d := devices[0]
	if d.Backend != "rocm" || d.MemoryKind != "dedicated" || d.ID != "rocm-card0" {
		t.Fatalf("unexpected ROCm identity/backend: %+v", d)
	}
	if d.TotalMiB == nil || *d.TotalMiB != 24576 || d.UsedMiB == nil || *d.UsedMiB != 4096 || d.FreeMiB == nil || *d.FreeMiB != 20480 {
		t.Fatalf("unexpected ROCm VRAM: %+v", d)
	}
	if d.Utilization == nil || *d.Utilization != 42 || d.Temperature == nil || *d.Temperature != 63.5 || d.PowerWatts == nil || *d.PowerWatts != 215.2 {
		t.Fatalf("unexpected ROCm telemetry: %+v", d)
	}
}

func TestGPUReportedZeroAndUnknownUsageAreDistinct(t *testing.T) {
	devices := intelDevices([]byte(`{"device_list":[
		{"device_id":0,"device_name":"idle","memory_physical_size_byte":1048576,"memory_used_byte":0},
		{"device_id":1,"device_name":"unknown","memory_physical_size_byte":1048576}
	]}`), 300)
	if len(devices) != 2 || devices[0].FreeMiB == nil || *devices[0].FreeMiB != 1 || devices[1].FreeMiB != nil {
		t.Fatalf("incorrect free memory: %+v", devices)
	}
	rocm := rocmDevices([]byte(`{"card0":{"VRAM Total Memory (B)":"+Inf","VRAM Used Memory (B)":"0"}}`), 300)
	if len(rocm) != 1 || rocm[0].TotalMiB != nil || rocm[0].FreeMiB != nil {
		t.Fatalf("non-finite memory breaks the entire heartbeat: %+v", rocm)
	}
}

func TestIntelDevicesParsing(t *testing.T) {
	fixture := []byte(`{
		"device_list": [
			{
				"device_id": 0,
				"device_name": "Intel Arc A770 Graphics",
				"memory_physical_size_byte": 17179869184,
				"memory_used_byte": 2147483648,
				"gpu_utilization": 31.5,
				"gpu_temperature": 54.0,
				"gpu_power": 110.0
			}
		]
	}`)
	devices := intelDevices(fixture, 300)
	if len(devices) != 1 {
		t.Fatalf("expected 1 Intel device, got %+v", devices)
	}
	d := devices[0]
	if d.Backend != "intel" || d.MemoryKind != "dedicated" || d.ID != "intel-xpu-0" {
		t.Fatalf("unexpected Intel identity/backend: %+v", d)
	}
	if d.TotalMiB == nil || *d.TotalMiB != 16384 || d.UsedMiB == nil || *d.UsedMiB != 2048 || d.FreeMiB == nil || *d.FreeMiB != 14336 {
		t.Fatalf("unexpected Intel VRAM: %+v", d)
	}
	if d.Utilization == nil || *d.Utilization != 31.5 {
		t.Fatalf("unexpected Intel utilization: %+v", d)
	}
}
