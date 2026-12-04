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
