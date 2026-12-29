/* Made by gen_580.py from the public headers of 580.178.04. Do not edit. */
/* Lists behind pointers: command, offset of the pointer, offset and width of the count, bytes of one item. Width 0: the list has `item`
 * bytes. square: count * count items. */
static const struct nested_rule { uint32_t cmd; uint16_t ptr, count_at; uint8_t count_size; uint16_t item; uint8_t square; } NESTED[] = {
    {0x101, 8, 0, 4, 1, 0},  /* NV0000_CTRL_CMD_SYSTEM_GET_BUILD_VERSION pDriverVersionBuffer */
    {0x101, 16, 0, 4, 1, 0},  /* NV0000_CTRL_CMD_SYSTEM_GET_BUILD_VERSION pVersionBuffer */
    {0x101, 24, 0, 4, 1, 0},  /* NV0000_CTRL_CMD_SYSTEM_GET_BUILD_VERSION pTitleBuffer */
    {0x127, 160, 128, 4, 4, 1},  /* NV0000_CTRL_CMD_SYSTEM_GET_P2P_CAPS busPeerIds */
    {0x127, 168, 128, 4, 4, 1},  /* NV0000_CTRL_CMD_SYSTEM_GET_P2P_CAPS busEgmPeerIds */
    {0x130, 8, 16, 2, 1, 0},  /* NV0000_CTRL_CMD_SYSTEM_EXECUTE_ACPI_METHOD inData */
    {0x130, 24, 32, 2, 1, 0},  /* NV0000_CTRL_CMD_SYSTEM_EXECUTE_ACPI_METHOD outData */
    {0x202, 16, 0, 0, 128, 0},  /* NV0000_CTRL_CMD_GPU_GET_ID_INFO szName */
    {0x283, 16, 8, 4, 4, 0},  /* NV0000_CTRL_CMD_IDLE_CHANNELS phClients */
    {0x283, 24, 8, 4, 4, 0},  /* NV0000_CTRL_CMD_IDLE_CHANNELS phDevices */
    {0x283, 32, 8, 4, 4, 0},  /* NV0000_CTRL_CMD_IDLE_CHANNELS phChannels */
    {0x602, 0, 12, 4, 1, 0},  /* NV0000_CTRL_CMD_NVD_GET_DUMP pBuffer */
    {0x3e0103, 0, 8, 4, 8, 0},  /* NV003E_CTRL_CMD_GET_SURFACE_PHYS_PAGES pPages */
    {0x410110, 8, 0, 4, 8, 0},  /* NV0041_CTRL_CMD_GET_SURFACE_INFO surfaceInfoList */
    {0x730120, 8, 16, 2, 1, 0},  /* NV0073_CTRL_CMD_SYSTEM_EXECUTE_ACPI_METHOD inData */
    {0x730120, 24, 32, 2, 1, 0},  /* NV0073_CTRL_CMD_SYSTEM_EXECUTE_ACPI_METHOD outData */
    {0x800201, 8, 0, 4, 4, 0},  /* NV0080_CTRL_CMD_GPU_GET_CLASSLIST classList */
    {0x801102, 8, 0, 4, 1, 0},  /* NV0080_CTRL_CMD_GR_GET_CAPS capsTbl */
    {0x801104, 8, 0, 4, 8, 0},  /* NV0080_CTRL_CMD_GR_GET_INFO grInfoList */
    {0x801301, 8, 0, 4, 1, 0},  /* NV0080_CTRL_CMD_FB_GET_CAPS capsTbl */
    {0x801401, 8, 0, 4, 1, 0},  /* NV0080_CTRL_CMD_HOST_GET_CAPS capsTbl */
    {0x801701, 8, 0, 4, 1, 0},  /* NV0080_CTRL_CMD_FIFO_GET_CAPS capsTbl */
    {0x80170d, 8, 0, 4, 4, 0},  /* NV0080_CTRL_CMD_FIFO_GET_CHANNELLIST pChannelHandleList */
    {0x80170d, 16, 0, 4, 4, 0},  /* NV0080_CTRL_CMD_FIFO_GET_CHANNELLIST pChannelList */
    {0x80180f, 48, 0, 0, 16, 0},  /* NV0080_CTRL_CMD_DMA_UPDATE_PDE_2 pPdeBuffer */
    {0x801b01, 8, 0, 4, 1, 0},  /* NV0080_CTRL_CMD_MSENC_GET_CAPS capsTbl */
    {0x801c01, 8, 0, 4, 1, 0},  /* NV0080_CTRL_CMD_BSP_GET_CAPS capsTbl */
    {0x20800101, 8, 0, 4, 8, 0},  /* NV2080_CTRL_CMD_GPU_GET_INFO gpuInfoList */
    {0x20800122, 24, 20, 4, 32, 0},  /* NV2080_CTRL_CMD_GPU_EXEC_REG_OPS regOps */
    {0x20800123, 8, 0, 4, 4, 0},  /* NV2080_CTRL_CMD_GPU_GET_ENGINES engineList */
    {0x20800124, 8, 4, 4, 4, 0},  /* NV2080_CTRL_CMD_GPU_GET_ENGINE_CLASSLIST classList */
    {0x2080016e, 8, 0, 4, 32, 0},  /* NV2080_CTRL_GPU_GET_NVENC_SW_SESSION_INFO sessionInfoTbl */
    {0x208001e8, 24, 4, 4, 4, 0},  /* NV2080_CTRL_CMD_GPU_RPC_GSP_TEST data */
    {0x20800610, 16, 28, 4, 1, 0},  /* NV2080_CTRL_CMD_I2C_ACCESS data */
    {0x20800802, 8, 0, 4, 8, 0},  /* NV2080_CTRL_CMD_BIOS_GET_INFO biosInfoList */
    {0x20800803, 1048, 1056, 4, 1, 0},  /* NV2080_CTRL_CMD_BIOS_GET_NBSI retBuf */
    {0x20800806, 16, 24, 4, 1, 0},  /* NV2080_CTRL_CMD_BIOS_GET_NBSI_OBJ retBuf */
    {0x20801201, 8, 0, 4, 8, 0},  /* NV2080_CTRL_CMD_GR_GET_INFO grInfoList */
    {0x20801301, 8, 0, 4, 8, 0},  /* NV2080_CTRL_CMD_FB_GET_INFO fbInfoList */
    {0x20801802, 8, 0, 4, 8, 0},  /* NV2080_CTRL_CMD_BUS_GET_INFO busInfoList */
    {0x20802204, 16, 24, 4, 1, 0},  /* NV2080_CTRL_CMD_RC_READ_VIRTUAL_MEM bufferPtr */
    {0x20802402, 0, 12, 4, 1, 0},  /* NV2080_CTRL_CMD_NVD_GET_DUMP pBuffer */
    {0x20802a01, 8, 4, 4, 1, 0},  /* NV2080_CTRL_CMD_CE_GET_CAPS capsTbl */
    {0x402c0102, 24, 16, 4, 1, 0},  /* NV402C_CTRL_CMD_I2C_INDEXED pMessage */
    {0x83de0315, 16, 4, 4, 1, 0},  /* NV83DE_CTRL_CMD_DEBUG_READ_MEMORY buffer */
    {0x83de0316, 16, 4, 4, 1, 0},  /* NV83DE_CTRL_CMD_DEBUG_WRITE_MEMORY buffer */
    {0x83de0326, 0, 8, 4, 1, 0},  /* NV83DE_CTRL_CMD_DEBUG_READ_BATCH_MEMORY pData */
    {0x83de0327, 0, 8, 4, 1, 0},  /* NV83DE_CTRL_CMD_DEBUG_WRITE_BATCH_MEMORY pData */
    {0xa0bc0101, 24, 16, 4, 16, 0},  /* NVA0BC_CTRL_CMD_NVENC_SW_SESSION_UPDATE_INFO timestampBuffer */
    {0xb06f010c, 8, 4, 4, 1, 0},  /* NVB06F_CTRL_CMD_GET_ENGINE_CTX_DATA pEngineCtxBuff */
    {0xb06f010d, 8, 4, 4, 1, 0},  /* NVB06F_CTRL_CMD_MIGRATE_ENGINE_CTX_DATA pEngineCtxBuff */
    {0xa0830103, 0, 8, 4, 1, 0},  /* virtual display default EDID: pointer 0, size at 8 */
};
/* UVM ioctls: request number, size of the block, offset of rmStatus (0: the block has none). */
static const struct uvm_layout { uint32_t request, size, status; } UVM_BLOCKS[] = {
    {0x1, 24, 16},  /* UVM_RESERVE_VA */
    {0x2, 24, 16},  /* UVM_RELEASE_VA */
    {0x3, 48, 40},  /* UVM_REGION_COMMIT */
    {0x4, 24, 16},  /* UVM_REGION_DECOMMIT */
    {0x5, 48, 40},  /* UVM_REGION_SET_STREAM */
    {0x6, 16, 8},  /* UVM_SET_STREAM_RUNNING */
    {0x7, 272, 264},  /* UVM_SET_STREAM_STOPPED */
    {0x9, 44, 40},  /* UVM_RUN_TEST */
    {0xa, 24, 20},  /* UVM_ADD_SESSION */
    {0xb, 8, 4},  /* UVM_REMOVE_SESSION */
    {0xc, 908, 904},  /* UVM_ENABLE_COUNTERS */
    {0xd, 48, 40},  /* UVM_MAP_COUNTER */
    {0xe, 32, 28},  /* UVM_CREATE_EVENT_QUEUE */
    {0xf, 12, 8},  /* UVM_REMOVE_EVENT_QUEUE */
    {0x10, 56, 48},  /* UVM_MAP_EVENT_QUEUE */
    {0x11, 20, 16},  /* UVM_EVENT_CTRL */
    {0x12, 536, 528},  /* UVM_REGISTER_MPS_SERVER */
    {0x13, 16, 8},  /* UVM_REGISTER_MPS_CLIENT */
    {0x14, 520, 516},  /* UVM_GET_GPU_UUID_TABLE */
    {0x17, 16, 8},  /* UVM_CREATE_RANGE_GROUP */
    {0x18, 16, 8},  /* UVM_DESTROY_RANGE_GROUP */
    {0x19, 32, 28},  /* UVM_REGISTER_GPU_VASPACE */
    {0x1a, 20, 16},  /* UVM_UNREGISTER_GPU_VASPACE */
    {0x1b, 56, 48},  /* UVM_REGISTER_CHANNEL */
    {0x1c, 28, 24},  /* UVM_UNREGISTER_CHANNEL */
    {0x1d, 36, 32},  /* UVM_ENABLE_PEER_ACCESS */
    {0x1e, 36, 32},  /* UVM_DISABLE_PEER_ACCESS */
    {0x1f, 32, 24},  /* UVM_SET_RANGE_GROUP */
    {0x21, 9264, 9260},  /* UVM_MAP_EXTERNAL_ALLOCATION */
    {0x22, 24, 16},  /* UVM_FREE */
    {0x23, 24, 16},  /* UVM_MEM_MAP */
    {0x25, 40, 36},  /* UVM_REGISTER_GPU */
    {0x26, 20, 16},  /* UVM_UNREGISTER_GPU */
    {0x27, 8, 4},  /* UVM_PAGEABLE_MEM_ACCESS */
    {0x28, 272, 264},  /* UVM_PREVENT_MIGRATION_RANGE_GROUPS */
    {0x29, 272, 264},  /* UVM_ALLOW_MIGRATION_RANGE_GROUPS */
    {0x2a, 40, 36},  /* UVM_SET_PREFERRED_LOCATION */
    {0x2b, 24, 16},  /* UVM_UNSET_PREFERRED_LOCATION */
    {0x2c, 24, 16},  /* UVM_ENABLE_READ_DUPLICATION */
    {0x2d, 24, 16},  /* UVM_DISABLE_READ_DUPLICATION */
    {0x2e, 40, 32},  /* UVM_SET_ACCESSED_BY */
    {0x2f, 40, 32},  /* UVM_UNSET_ACCESSED_BY */
    {0x33, 80, 72},  /* UVM_MIGRATE */
    {0x35, 32, 24},  /* UVM_MIGRATE_RANGE_GROUP */
    {0x36, 20, 16},  /* UVM_ENABLE_SYSTEM_WIDE_ATOMICS */
    {0x37, 20, 16},  /* UVM_DISABLE_SYSTEM_WIDE_ATOMICS */
    {0x38, 56, 48},  /* UVM_TOOLS_INIT_EVENT_TRACKER */
    {0x39, 8, 4},  /* UVM_TOOLS_SET_NOTIFICATION_THRESHOLD */
    {0x3a, 16, 8},  /* UVM_TOOLS_EVENT_QUEUE_ENABLE_EVENTS */
    {0x3b, 16, 8},  /* UVM_TOOLS_EVENT_QUEUE_DISABLE_EVENTS */
    {0x3c, 16, 8},  /* UVM_TOOLS_ENABLE_COUNTERS */
    {0x3d, 16, 8},  /* UVM_TOOLS_DISABLE_COUNTERS */
    {0x3e, 40, 32},  /* UVM_TOOLS_READ_PROCESS_MEMORY */
    {0x3f, 40, 32},  /* UVM_TOOLS_WRITE_PROCESS_MEMORY */
    {0x40, 16, 8},  /* UVM_TOOLS_GET_PROCESSOR_UUID_TABLE */
    {0x41, 40, 32},  /* UVM_MAP_DYNAMIC_PARALLELISM_REGION */
    {0x42, 40, 32},  /* UVM_UNMAP_EXTERNAL */
    {0x43, 4, 0},  /* UVM_TOOLS_FLUSH_EVENTS */
    {0x44, 9248, 9240},  /* UVM_ALLOC_SEMAPHORE_POOL */
    {0x45, 4, 0},  /* UVM_CLEAN_UP_ZOMBIE_RESOURCES */
    {0x46, 24, 20},  /* UVM_PAGEABLE_MEM_ACCESS_ON_GPU */
    {0x47, 24, 20},  /* UVM_POPULATE_PAGEABLE */
    {0x48, 24, 16},  /* UVM_VALIDATE_VA_RANGE */
    {0x49, 24, 16},  /* UVM_CREATE_EXTERNAL_RANGE */
    {0x4a, 40, 32},  /* UVM_MAP_EXTERNAL_SPARSE */
    {0x4b, 8, 4},  /* UVM_MM_INITIALIZE */
    {0x4c, 56, 48},  /* UVM_TOOLS_INIT_EVENT_TRACKER_V2 */
    {0x4d, 16, 8},  /* UVM_TOOLS_GET_PROCESSOR_UUID_TABLE_V2 */
    {0x4e, 56, 52},  /* UVM_ALLOC_DEVICE_P2P */
    {0x4f, 4, 0},  /* UVM_CLEAR_ALL_ACCESS_COUNTERS */
    {0x50, 32, 24},  /* UVM_DISCARD */
    {0x7ff, 8, 4},  /* UVM_IS_8_SUPPORTED */
    {0x30000001, 16, 8},  /* UVM_INITIALIZE */
};
/* NVKMS: ioctl (NvKmsIoctlParams.cmd), offset of the pointer in the parameters, offset of the NvBool that says it is used (0xffffffff: none),
 * offset and width of the count (width 0: the list has `item` bytes), bytes of one item. */
static const struct nvkms_rule { uint32_t cmd, ptr, used, count_at; uint8_t count_size; uint32_t item; } NVKMS[] = {
    {9, 384, 368, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[0].head[0].flip.lut.input.pRamps */
    {9, 400, 392, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[0].head[0].flip.lut.output.pRamps */
    {9, 5256, 5240, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[0].head[1].flip.lut.input.pRamps */
    {9, 5272, 5264, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[0].head[1].flip.lut.output.pRamps */
    {9, 10128, 10112, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[0].head[2].flip.lut.input.pRamps */
    {9, 10144, 10136, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[0].head[2].flip.lut.output.pRamps */
    {9, 15000, 14984, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[0].head[3].flip.lut.input.pRamps */
    {9, 15016, 15008, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[0].head[3].flip.lut.output.pRamps */
    {9, 19880, 19864, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[1].head[0].flip.lut.input.pRamps */
    {9, 19896, 19888, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[1].head[0].flip.lut.output.pRamps */
    {9, 24752, 24736, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[1].head[1].flip.lut.input.pRamps */
    {9, 24768, 24760, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[1].head[1].flip.lut.output.pRamps */
    {9, 29624, 29608, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[1].head[2].flip.lut.input.pRamps */
    {9, 29640, 29632, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[1].head[2].flip.lut.output.pRamps */
    {9, 34496, 34480, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[1].head[3].flip.lut.input.pRamps */
    {9, 34512, 34504, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[1].head[3].flip.lut.output.pRamps */
    {9, 39376, 39360, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[2].head[0].flip.lut.input.pRamps */
    {9, 39392, 39384, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[2].head[0].flip.lut.output.pRamps */
    {9, 44248, 44232, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[2].head[1].flip.lut.input.pRamps */
    {9, 44264, 44256, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[2].head[1].flip.lut.output.pRamps */
    {9, 49120, 49104, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[2].head[2].flip.lut.input.pRamps */
    {9, 49136, 49128, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[2].head[2].flip.lut.output.pRamps */
    {9, 53992, 53976, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[2].head[3].flip.lut.input.pRamps */
    {9, 54008, 54000, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[2].head[3].flip.lut.output.pRamps */
    {9, 58872, 58856, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[3].head[0].flip.lut.input.pRamps */
    {9, 58888, 58880, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[3].head[0].flip.lut.output.pRamps */
    {9, 63744, 63728, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[3].head[1].flip.lut.input.pRamps */
    {9, 63760, 63752, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[3].head[1].flip.lut.output.pRamps */
    {9, 68616, 68600, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[3].head[2].flip.lut.input.pRamps */
    {9, 68632, 68624, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[3].head[2].flip.lut.output.pRamps */
    {9, 73488, 73472, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[3].head[3].flip.lut.input.pRamps */
    {9, 73504, 73496, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[3].head[3].flip.lut.output.pRamps */
    {9, 78368, 78352, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[4].head[0].flip.lut.input.pRamps */
    {9, 78384, 78376, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[4].head[0].flip.lut.output.pRamps */
    {9, 83240, 83224, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[4].head[1].flip.lut.input.pRamps */
    {9, 83256, 83248, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[4].head[1].flip.lut.output.pRamps */
    {9, 88112, 88096, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[4].head[2].flip.lut.input.pRamps */
    {9, 88128, 88120, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[4].head[2].flip.lut.output.pRamps */
    {9, 92984, 92968, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[4].head[3].flip.lut.input.pRamps */
    {9, 93000, 92992, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[4].head[3].flip.lut.output.pRamps */
    {9, 97864, 97848, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[5].head[0].flip.lut.input.pRamps */
    {9, 97880, 97872, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[5].head[0].flip.lut.output.pRamps */
    {9, 102736, 102720, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[5].head[1].flip.lut.input.pRamps */
    {9, 102752, 102744, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[5].head[1].flip.lut.output.pRamps */
    {9, 107608, 107592, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[5].head[2].flip.lut.input.pRamps */
    {9, 107624, 107616, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[5].head[2].flip.lut.output.pRamps */
    {9, 112480, 112464, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[5].head[3].flip.lut.input.pRamps */
    {9, 112496, 112488, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[5].head[3].flip.lut.output.pRamps */
    {9, 117360, 117344, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[6].head[0].flip.lut.input.pRamps */
    {9, 117376, 117368, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[6].head[0].flip.lut.output.pRamps */
    {9, 122232, 122216, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[6].head[1].flip.lut.input.pRamps */
    {9, 122248, 122240, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[6].head[1].flip.lut.output.pRamps */
    {9, 127104, 127088, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[6].head[2].flip.lut.input.pRamps */
    {9, 127120, 127112, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[6].head[2].flip.lut.output.pRamps */
    {9, 131976, 131960, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[6].head[3].flip.lut.input.pRamps */
    {9, 131992, 131984, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[6].head[3].flip.lut.output.pRamps */
    {9, 136856, 136840, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[7].head[0].flip.lut.input.pRamps */
    {9, 136872, 136864, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[7].head[0].flip.lut.output.pRamps */
    {9, 141728, 141712, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[7].head[1].flip.lut.input.pRamps */
    {9, 141744, 141736, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[7].head[1].flip.lut.output.pRamps */
    {9, 146600, 146584, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[7].head[2].flip.lut.input.pRamps */
    {9, 146616, 146608, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[7].head[2].flip.lut.output.pRamps */
    {9, 151472, 151456, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[7].head[3].flip.lut.input.pRamps */
    {9, 151488, 151480, 0, 0, 6144},  /* NVKMS_IOCTL_SET_MODE request.disp[7].head[3].flip.lut.output.pRamps */
    {12, 32, 16, 0, 0, 6144},  /* NVKMS_IOCTL_SET_LUT request.common.input.pRamps */
    {12, 48, 40, 0, 0, 6144},  /* NVKMS_IOCTL_SET_LUT request.common.output.pRamps */
    {15, 8, 4294967295, 16, 4, 4488},  /* NVKMS_IOCTL_FLIP request.pFlipHead */
    {7, 200, 4294967295, 192, 4, 1},  /* NVKMS_IOCTL_VALIDATE_MODE_INDEX request.pInfoString */
    {8, 280, 4294967295, 272, 4, 1},  /* NVKMS_IOCTL_VALIDATE_MODE request.pInfoString */
    {50, 16, 4294967295, 8, 2, 8},  /* NVKMS_IOCTL_SET_SWAP_GROUP_CLIP_LIST request.pClipList */
};
/* The pointers in each item of a flip's list (ioctl NVKMS_FLIP): offset in the item, offset of its NvBool, bytes. */
static const struct nvkms_head_rule { uint32_t ptr, used, size; } NVKMS_FLIP_HEAD[] = {
    {88, 72, 6144},  /* flip head: lut.input.pRamps */
    {104, 96, 6144},  /* flip head: lut.output.pRamps */
};
enum { NVKMS_FLIP = 15 };
