set(REQUIRES esp_wifi esp_netif esp_event nvs_flash lwip driver
    esp_timer heap esp_common)
if(IDF_TARGET STREQUAL "esp32s2")
    # S2 Mini: USB OTG + TinyUSB CDC-ACM (no USB Serial/JTAG).
    list(APPEND REQUIRES esp_tinyusb)
else()
    # ESP32-S3: native USB Serial/JTAG CDC.
    list(APPEND REQUIRES esp_driver_usb_serial_jtag)
endif()

idf_component_register(
    SRCS
        "app_main.c"
        "proto.c"
        "usb_link.c"
        "radio_ap.c"
        "promisc.c"
        "static_key.c"
        "udp_relay.c"
        "tcp_relay.c"
    INCLUDE_DIRS "."
    REQUIRES ${REQUIRES}
)
