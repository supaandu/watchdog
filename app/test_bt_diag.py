import bt_diag


def test_phone_link_seen_in_process_list():
    listing = '"explorer.exe","1"\n"PhoneExperienceHost.exe","2"\n"CrossDeviceService.exe","3"\n'
    assert bt_diag.phone_link_processes(listing) == ("CrossDeviceService.exe", "PhoneExperienceHost.exe")


def test_no_phone_link_processes():
    assert bt_diag.phone_link_processes('"explorer.exe","1"\n') == ()


def test_summary_wording():
    devices = [bt_diag.DeviceView(link_up=False, listed_now=0, remembered=5)]
    text = bt_diag.summary(devices, ("CrossDeviceService.exe",))
    assert text == ("phone 1: classic link down, 0 services listed now, 5 remembered; "
                    "Windows phone services running: CrossDeviceService.exe")


def test_summary_without_devices_or_phone_link():
    assert bt_diag.summary([], ()) == "no paired phone offers messages; Windows phone services running: none"
