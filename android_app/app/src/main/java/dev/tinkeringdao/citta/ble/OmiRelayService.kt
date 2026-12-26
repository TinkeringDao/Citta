package dev.tinkeringdao.citta.ble

import android.Manifest
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioManager
import android.os.Build
import android.os.IBinder
import android.os.ParcelUuid
import android.os.PowerManager
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import dev.tinkeringdao.citta.MainActivity
import dev.tinkeringdao.citta.data.CittaRepository
import dev.tinkeringdao.citta.data.CustodySpoolStore
import dev.tinkeringdao.citta.data.SecurePrefs
import dev.tinkeringdao.citta.data.TailscaleMagicDns
import dev.tinkeringdao.citta.proto.OmiProtocolCore
import dev.tinkeringdao.citta.proto.PacketAssembler
import dev.tinkeringdao.citta.proto.RingInfo
import dev.tinkeringdao.citta.proto.RingStreamReassembler
import dev.tinkeringdao.citta.standalone.StandalonePipelineCoordinator
import dev.tinkeringdao.citta.standalone.StandaloneRuntimeRegistry
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString.Companion.toByteString
import java.util.Base64
import java.util.UUID

data class OmiRelayState(
    val running: Boolean = false,
    val bleConnected: Boolean = false,
    val deviceName: String = "Omi CV1",
    val deviceMac: String = "",
    val rssi: Int? = null,
    val batteryLevel: Int? = null,
    val isCharging: Boolean = false,
    val firmwareRev: String = "",
    val ringId: Long = 0L,
    val ringReadSeq: Long? = null,
    val ringWriteSeq: Long? = null,
    val ringUnreadRecords: Long = 0L,
    val ringSyncActive: Boolean = false,
    val ringSyncedTotal: Long = 0L,
    val liveFramesRelayed: Long = 0L,
    val spooledBatches: Int = 0,
    val activeRoute: String = "Offline",
    val statusNote: String = "Standby",
)

object OmiRelayStateHolder {
    private val _state = MutableStateFlow(OmiRelayState())
    val state: StateFlow<OmiRelayState> = _state.asStateFlow()

    fun update(transform: (OmiRelayState) -> OmiRelayState) {
        _state.value = transform(_state.value)
    }
}

/**
 * Foreground `connectedDevice` BLE service for Based Hardware Omi CV1 (nRF5340, FW 3.0.20+).
 *
 * Guarantees:
 * 1. Serialized single-flight GATT operations guarded by [gattMutex] to prevent Android GATT 133 races.
 * 2. Pure-Kotlin Gen-3 SD NAND Ring Custody safety gate (refuses `0x12`/`0x15` advance on FW < 3.0.20).
 * 3. Crash-safe 3-tier custody: every drained 444-byte SD batch is durably committed to WAL SQLite
 *    ([CustodySpoolStore]) BEFORE advancing the pendant read pointer, and deleted ONLY after the paired
 *    Citta Node returns HTTP 2xx ACK over authenticated LAN/Tailscale failover.
 */
@SuppressLint("MissingPermission")
class OmiRelayService : Service() {

    companion object {
        const val ACTION_START_RELAY = "dev.tinkeringdao.citta.START_RELAY"
        const val ACTION_STOP_RELAY = "dev.tinkeringdao.citta.STOP_RELAY"
        const val ACTION_SYNC_RING_NOW = "dev.tinkeringdao.citta.SYNC_RING_NOW"
        const val ACTION_FIND_PENDANT = "dev.tinkeringdao.citta.FIND_PENDANT"
        const val EXTRA_DEVICE_MAC = "extra_device_mac"

        val state: StateFlow<OmiRelayState>
            get() = OmiRelayStateHolder.state

        private const val TAG = "CittaOmiRelay"
        private const val CHANNEL_ID = "citta_omi_relay_channel"
        private const val NOTIFICATION_ID = 8101
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private lateinit var prefs: SecurePrefs
    private lateinit var spoolStore: CustodySpoolStore
    private lateinit var standaloneCoordinator: StandalonePipelineCoordinator
    private val repo = CittaRepository(
        tlsPinProvider = { if (::prefs.isInitialized) prefs.tlsSpkiPin() else "" },
    )

    private val standaloneBufLock = Any()
    private val standaloneOpusBuf = ArrayList<ByteArray>(256)
    @Volatile
    private var lastStandaloneFrameMs: Long = 0L

    private var supervisorJob: Job? = null
    private var gatt: BluetoothGatt? = null
    private var gattConnectStartedMs: Long = 0L
    private var gattAutoConnectPending: Boolean = false
    private var liveWs: WebSocket? = null

    @Volatile
    private var wsConnected: Boolean = false

    @Volatile
    private var wsConnecting: Boolean = false

    @Volatile
    private var isScanning: Boolean = false

    private var pendingScanPreferredMac: String = ""

    private val audioAssembler = PacketAssembler()
    private val ringAssembler = RingStreamReassembler()
    private val ringPackets = Channel<ByteArray>(capacity = 256)

    // Strictly serialized single-flight GATT operation gate
    private val gattMutex = Mutex()
    private var pendingGattOp: CompletableDeferred<Boolean>? = null
    private var pendingReadValue: CompletableDeferred<ByteArray?>? = null

    @Volatile
    private var ringDrainInFlight: Boolean = false

    @Volatile
    private var lastUptimeSec: Int = 0

    override fun onCreate() {
        super.onCreate()
        TailscaleMagicDns.bindContext(applicationContext)
        prefs = SecurePrefs(applicationContext)
        spoolStore = CustodySpoolStore(applicationContext)
        standaloneCoordinator = StandaloneRuntimeRegistry.get(applicationContext)
        ensureNotificationChannel()
        OmiRelayStateHolder.update { it.copy(spooledBatches = spoolStore.countPending()) }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP_RELAY -> {
                prefs.setBleRelayEnabled(false)
                stopRelayInternal()
                stopSelf()
                return START_NOT_STICKY
            }

            ACTION_SYNC_RING_NOW -> {
                if (hasBlePermissions()) {
                    promoteToForeground("Syncing Omi SD card...")
                    startSupervisorIfNeeded()
                    scope.launch {
                        if (OmiRelayStateHolder.state.value.bleConnected && gatt != null) {
                            drainAllRingRecords()
                        } else {
                            Log.i(TAG, "ACTION_SYNC_RING_NOW while disconnected — forcing fresh BLE scan & reconnect")
                            disconnectGatt("Reconnecting to sync SD...")
                            scanAndConnect(prefs.pairedOmiMac())
                        }
                    }
                } else {
                    OmiRelayStateHolder.update { it.copy(statusNote = "Bluetooth permissions required") }
                }
                return START_STICKY
            }

            ACTION_FIND_PENDANT -> {
                if (hasBlePermissions()) {
                    scope.launch {
                        if (OmiRelayStateHolder.state.value.bleConnected && gatt != null) {
                            val ok = triggerHaptic(3)
                            OmiRelayStateHolder.update {
                                it.copy(statusNote = if (ok) "Haptic buzz sent to pendant" else "Haptic command failed")
                            }
                        } else {
                            disconnectGatt("Reconnecting to find pendant...")
                            scanAndConnect(prefs.pairedOmiMac())
                        }
                    }
                } else {
                    OmiRelayStateHolder.update { it.copy(statusNote = "Bluetooth permissions required") }
                }
                return START_STICKY
            }

            else -> {
                val explicitMac = intent?.getStringExtra(EXTRA_DEVICE_MAC)?.trim()?.uppercase()
                if (!explicitMac.isNullOrBlank() && BluetoothAdapter.checkBluetoothAddress(explicitMac)) {
                    if (prefs.pairedOmiMac() != explicitMac) {
                        prefs.savePairedOmiMac(explicitMac)
                    }
                }
                if (!hasBlePermissions()) {
                    OmiRelayStateHolder.update {
                        it.copy(
                            running = false,
                            bleConnected = false,
                            statusNote = "Bluetooth permissions required",
                        )
                    }
                    stopSelf()
                    return START_NOT_STICKY
                }
                if (!promoteToForeground("Scanning for Omi CV1 pendant")) {
                    stopSelf()
                    return START_NOT_STICKY
                }
                prefs.setBleRelayEnabled(true)
                val alreadyRunning = supervisorJob?.isActive == true
                startSupervisorIfNeeded()
                if (alreadyRunning && !OmiRelayStateHolder.state.value.bleConnected) {
                    scope.launch {
                        Log.i(TAG, "ACTION_START_RELAY while disconnected — resetting stuck GATT & rescanning")
                        disconnectGatt("Restarting BLE scan...")
                        scanAndConnect(prefs.pairedOmiMac())
                    }
                }
                return START_STICKY
            }
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        stopRelayInternal()
        scope.cancel()
        super.onDestroy()
    }

    private fun hasBlePermissions(): Boolean {
        val scanGranted = ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.BLUETOOTH_SCAN,
        ) == PackageManager.PERMISSION_GRANTED
        val connectGranted = ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.BLUETOOTH_CONNECT,
        ) == PackageManager.PERMISSION_GRANTED
        return scanGranted && connectGranted
    }

    private fun promoteToForeground(summary: String): Boolean {
        val notification = buildNotification(summary)
        return runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(
                    NOTIFICATION_ID,
                    notification,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE,
                )
            } else {
                startForeground(NOTIFICATION_ID, notification)
            }
            true
        }.onFailure { err ->
            Log.w(TAG, "Unable to start foreground BLE service: ${err.message}")
            OmiRelayStateHolder.update {
                it.copy(running = false, statusNote = "Foreground service blocked: ${err.message}")
            }
        }.getOrDefault(false)
    }

    private fun updateNotification(summary: String) {
        runCatching {
            getSystemService(NotificationManager::class.java)?.notify(NOTIFICATION_ID, buildNotification(summary))
        }
    }

    private fun ensureNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "Omi CV1 BLE Capture & SD Custody",
                NotificationManager.IMPORTANCE_LOW,
            ).apply {
                description = "Maintains Omi CV1 BLE connection and syncs SD card recordings to your Citta Node."
            }
            getSystemService(NotificationManager::class.java)?.createNotificationChannel(channel)
        }
    }

    private fun buildNotification(text: String): Notification {
        val openIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
            .setContentTitle("Citta")
            .setContentText(text)
            .setOngoing(true)
            .setContentIntent(openIntent)
            .build()
    }

    private fun startSupervisorIfNeeded() {
        if (supervisorJob?.isActive == true) return
        OmiRelayStateHolder.update {
            it.copy(
                running = true,
                spooledBatches = spoolStore.countPending(),
                statusNote = "Starting BLE relay...",
            )
        }
        supervisorJob = scope.launch {
            var tick = 0
            while (isActive) {
                if (!hasBlePermissions()) {
                    disconnectGatt("Bluetooth permissions revoked")
                    OmiRelayStateHolder.update { it.copy(running = false) }
                    stopSelf()
                    break
                }

                val standalone = prefs.isStandaloneMode()
                val lanUrl = prefs.lanUrl()
                val tailscaleUrl = prefs.tailscaleUrl()
                val token = prefs.readDeviceToken().orEmpty()
                val reachable = if (!standalone && token.isNotBlank()) {
                    repo.probeReachableEndpoint(lanUrl, tailscaleUrl)
                } else {
                    null
                }
                val route = when {
                    standalone -> "On-Device"
                    reachable != null -> reachable.second
                    token.isBlank() -> "Unpaired"
                    else -> "Offline"
                }

                // Flush live standalone Opus utterance buffer after >= 2.5s silence
                if (standalone && lastStandaloneFrameMs > 0L &&
                    (System.currentTimeMillis() - lastStandaloneFrameMs) >= 2_500L
                ) {
                    val hasBuffered = synchronized(standaloneBufLock) { standaloneOpusBuf.isNotEmpty() }
                    if (hasBuffered) {
                        flushStandaloneAudioBuffer("silence")
                    }
                }

                // Flush offline spooled 444-byte SD batches locally (standalone) or to paired Citta Node
                if (standalone && spoolStore.countPending() > 0) {
                    val processed = flushSpooledBatchesStandalone()
                    if (processed > 0) {
                        OmiRelayStateHolder.update {
                            it.copy(
                                spooledBatches = spoolStore.countPending(),
                                statusNote = "Transcribed $processed SD batch(es) on-device",
                            )
                        }
                    }
                } else if (!standalone && reachable != null && spoolStore.countPending() > 0) {
                    val flushed = flushAllSpooledBatches(lanUrl, tailscaleUrl, token)
                    if (flushed > 0) {
                        OmiRelayStateHolder.update {
                            it.copy(
                                spooledBatches = spoolStore.countPending(),
                                statusNote = "Uploaded $flushed SD batch(es) via $route",
                            )
                        }
                    }
                }

                OmiRelayStateHolder.update {
                    it.copy(
                        activeRoute = route,
                        spooledBatches = spoolStore.countPending(),
                    )
                }

                val curState = OmiRelayStateHolder.state.value
                // Watchdog 1: reset stalled direct connectGatt(autoConnect=false) attempts after 12s
                if (!curState.bleConnected && gatt != null && !gattAutoConnectPending && gattConnectStartedMs > 0L &&
                    (System.currentTimeMillis() - gattConnectStartedMs) > 12_000L
                ) {
                    Log.w(TAG, "GATT direct-connect watchdog expired (>12s); resetting and rescanning")
                    disconnectGatt("Reconnect timeout, rescanning...")
                }
                // Watchdog 2: recycle idle autoConnect=true GATT handles every 30s to run a fresh active BLE scan
                if (!curState.bleConnected && gatt != null && gattAutoConnectPending && gattConnectStartedMs > 0L &&
                    (System.currentTimeMillis() - gattConnectStartedMs) >= 30_000L
                ) {
                    Log.i(TAG, "Recycling 30s idle autoConnect GATT handle to run fresh active BLE scan")
                    disconnectGatt("Refreshing BLE scan...")
                }

                if (!curState.bleConnected && gatt == null && !isScanning) {
                    scanAndConnect(prefs.pairedOmiMac())
                } else if (curState.bleConnected && gatt != null) {
                    if (!standalone && reachable != null && !wsConnected && !wsConnecting) {
                        openLiveWebSocket()
                    }
                    if (!standalone && wsConnected) {
                        sendTelemetryOverWs()
                    }
                    if (tick % 3 == 0 && !ringDrainInFlight) {
                        pollBatteryChargingAndRing()
                    }
                    val unread = OmiRelayStateHolder.state.value.ringUnreadRecords
                    val fw = OmiRelayStateHolder.state.value.firmwareRev
                    if (unread > 0L && !ringDrainInFlight && OmiProtocolCore.isRingCustodySupported(fw)) {
                        launch { drainAllRingRecords() }
                    }
                    val st = OmiRelayStateHolder.state.value
                    val bat = st.batteryLevel?.let { " $it%${if (st.isCharging) "+" else ""}" } ?: ""
                    updateNotification("Omi connected$bat ($route)")
                }

                tick++
                delay(5000)
            }
        }
    }

    private fun stopRelayInternal() {
        supervisorJob?.cancel()
        supervisorJob = null
        disconnectGatt("Standby")
        OmiRelayStateHolder.update {
            it.copy(
                running = false,
                bleConnected = false,
                ringSyncActive = false,
                statusNote = "Standby",
            )
        }
    }

    private fun disconnectGatt(reason: String) {
        stopBleScan()
        if (prefs.isStandaloneMode()) {
            flushStandaloneAudioBuffer("disconnect")
        }
        if (wsConnected) {
            runCatching { liveWs?.send("""{"action":"flush"}""") }
        }
        runCatching { liveWs?.close(1000, reason) }
        liveWs = null
        wsConnected = false
        wsConnecting = false
        runCatching { gatt?.disconnect() }
        runCatching { gatt?.close() }
        gatt = null
        gattConnectStartedMs = 0L
        gattAutoConnectPending = false
        audioAssembler.reset()
        ringAssembler.clear()
        OmiRelayStateHolder.update {
            it.copy(
                bleConnected = false,
                ringSyncActive = false,
                statusNote = reason,
            )
        }
    }

    private fun bluetoothAdapter(): BluetoothAdapter? =
        getSystemService(BluetoothManager::class.java)?.adapter

    private fun scanAndConnect(preferredMac: String) {
        if (!hasBlePermissions()) return
        val adapter = bluetoothAdapter() ?: return
        if (!adapter.isEnabled) {
            OmiRelayStateHolder.update { it.copy(statusNote = "Bluetooth is turned off") }
            return
        }

        pendingScanPreferredMac = preferredMac.trim().uppercase()
        val scanner = adapter.bluetoothLeScanner
        if (scanner == null) {
            tryDirectFallbackConnect(adapter, pendingScanPreferredMac)
            return
        }

        // Perform a real BLE scan first so Android caches the random-static address type
        isScanning = true
        OmiRelayStateHolder.update { it.copy(statusNote = "Scanning for Omi CV1...") }

        val filters = mutableListOf(
            ScanFilter.Builder().setServiceUuid(ParcelUuid(OmiProtocolCore.AUDIO_SERVICE_UUID)).build(),
            ScanFilter.Builder().setDeviceName("Omi").build(),
        )
        if (pendingScanPreferredMac.isNotBlank() && BluetoothAdapter.checkBluetoothAddress(pendingScanPreferredMac)) {
            filters.add(ScanFilter.Builder().setDeviceAddress(pendingScanPreferredMac).build())
        }
        val settings = ScanSettings.Builder()
            .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
            .build()

        runCatching { scanner.startScan(filters, settings, scanCallback) }
            .onFailure {
                isScanning = false
                Log.w(TAG, "BLE scan failed (${it.message}); trying direct fallback")
                tryDirectFallbackConnect(adapter, pendingScanPreferredMac)
            }

        scope.launch {
            delay(4500)
            if (isScanning) {
                stopBleScan()
                if (gatt == null && !OmiRelayStateHolder.state.value.bleConnected) {
                    tryDirectFallbackConnect(adapter, pendingScanPreferredMac)
                }
            }
        }
    }

    private fun tryDirectFallbackConnect(adapter: BluetoothAdapter, mac: String) {
        if (mac.isBlank() || !BluetoothAdapter.checkBluetoothAddress(mac)) return
        val dev = runCatching { adapter.getRemoteDevice(mac) }.getOrNull() ?: return
        Log.i(TAG, "No advert matched; attempting autoConnect fallback to paired device")
        connectDevice(dev, autoConnect = true)
    }

    private fun stopBleScan() {
        if (!isScanning) return
        isScanning = false
        runCatching { bluetoothAdapter()?.bluetoothLeScanner?.stopScan(scanCallback) }
    }

    private val scanCallback = object : ScanCallback() {
        override fun onScanResult(callbackType: Int, result: ScanResult) {
            val dev = result.device ?: return
            val mac = dev.address.uppercase()
            val name = dev.name ?: result.scanRecord?.deviceName ?: ""
            val hasAudioSvc = result.scanRecord?.serviceUuids?.any {
                it.uuid == OmiProtocolCore.AUDIO_SERVICE_UUID
            } == true
            val macMatch = pendingScanPreferredMac.isNotBlank() && mac == pendingScanPreferredMac
            if (macMatch || hasAudioSvc || name.contains("omi", ignoreCase = true) || name.contains("friend", ignoreCase = true)) {
                stopBleScan()
                if (prefs.pairedOmiMac() != mac) {
                    prefs.savePairedOmiMac(mac)
                }
                OmiRelayStateHolder.update {
                    it.copy(
                        deviceMac = mac,
                        deviceName = name.ifBlank { "Omi CV1" },
                        rssi = result.rssi,
                    )
                }
                connectDevice(dev)
            }
        }
    }

    private fun connectDevice(device: BluetoothDevice, autoConnect: Boolean = false) {
        if (gatt != null || !hasBlePermissions()) return
        gattConnectStartedMs = System.currentTimeMillis()
        gattAutoConnectPending = autoConnect
        OmiRelayStateHolder.update {
            it.copy(
                deviceMac = device.address.uppercase(),
                statusNote = if (autoConnect) "Waiting for Omi CV1..." else "Connecting to Omi CV1...",
            )
        }
        gatt = device.connectGatt(this, autoConnect, gattCallback, BluetoothDevice.TRANSPORT_LE)
    }

    private val gattCallback = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(g: BluetoothGatt, status: Int, newState: Int) {
            gattConnectStartedMs = 0L
            gattAutoConnectPending = false
            if (newState == BluetoothProfile.STATE_CONNECTED && status == BluetoothGatt.GATT_SUCCESS) {
                OmiRelayStateHolder.update {
                    it.copy(
                        bleConnected = true,
                        deviceMac = g.device.address.uppercase(),
                        statusNote = "Negotiating MTU 517...",
                    )
                }
                g.requestMtu(517)
            } else {
                pendingGattOp?.complete(false)
                pendingReadValue?.complete(null)
                if (prefs.isStandaloneMode()) {
                    flushStandaloneAudioBuffer("ble_disconnect")
                }
                runCatching { g.close() }
                if (gatt === g) gatt = null
                wsConnected = false
                wsConnecting = false
                runCatching { liveWs?.close(1000, "BLE disconnected") }
                liveWs = null
                OmiRelayStateHolder.update {
                    it.copy(
                        bleConnected = false,
                        ringSyncActive = false,
                        statusNote = "BLE disconnected (status=$status)",
                    )
                }
            }
        }

        override fun onMtuChanged(g: BluetoothGatt, mtu: Int, status: Int) {
            g.discoverServices()
        }

        override fun onServicesDiscovered(g: BluetoothGatt, status: Int) {
            if (status != BluetoothGatt.GATT_SUCCESS) {
                disconnectGatt("Service discovery failed ($status)")
                return
            }
            scope.launch { initializeConnectedSession(g) }
        }

        override fun onDescriptorWrite(g: BluetoothGatt, descriptor: BluetoothGattDescriptor, status: Int) {
            pendingGattOp?.complete(status == BluetoothGatt.GATT_SUCCESS)
        }

        override fun onCharacteristicWrite(g: BluetoothGatt, characteristic: BluetoothGattCharacteristic, status: Int) {
            pendingGattOp?.complete(status == BluetoothGatt.GATT_SUCCESS)
        }

        override fun onCharacteristicRead(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            value: ByteArray,
            status: Int,
        ) {
            pendingReadValue?.complete(if (status == BluetoothGatt.GATT_SUCCESS) value else null)
        }

        @Deprecated("Deprecated in API 33")
        override fun onCharacteristicRead(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            status: Int,
        ) {
            @Suppress("DEPRECATION")
            val v = characteristic.value
            pendingReadValue?.complete(if (status == BluetoothGatt.GATT_SUCCESS) v else null)
        }

        override fun onCharacteristicChanged(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            value: ByteArray,
        ) {
            handleNotification(characteristic.uuid, value)
        }

        @Deprecated("Deprecated in API 33")
        override fun onCharacteristicChanged(g: BluetoothGatt, characteristic: BluetoothGattCharacteristic) {
            @Suppress("DEPRECATION")
            val v = characteristic.value ?: return
            handleNotification(characteristic.uuid, v)
        }
    }

    private suspend fun initializeConnectedSession(g: BluetoothGatt) {
        // 1. Read Firmware Revision (2A26), Battery (2A19), Charging (19B10013), Telemetry (19B10041)
        readChar(g, OmiProtocolCore.DEVICE_INFO_SERVICE_UUID, OmiProtocolCore.DIS_FIRMWARE_REV_UUID)?.let { bytes ->
            val fw = bytes.toString(Charsets.UTF_8).trim('\u0000', ' ')
            if (fw.isNotBlank()) {
                OmiRelayStateHolder.update { it.copy(firmwareRev = fw) }
            }
        }
        readChar(g, OmiProtocolCore.BATTERY_SERVICE_UUID, OmiProtocolCore.BATTERY_LEVEL_UUID)?.let { bytes ->
            if (bytes.isNotEmpty()) {
                OmiRelayStateHolder.update { it.copy(batteryLevel = bytes[0].toInt() and 0xFF) }
            }
        }
        readChar(g, OmiProtocolCore.SETTINGS_SERVICE_UUID, OmiProtocolCore.CHARGING_STATE_UUID)?.let { bytes ->
            if (bytes.isNotEmpty()) {
                OmiRelayStateHolder.update { it.copy(isCharging = bytes[0].toInt() == 1) }
            }
        }
        readChar(g, OmiProtocolCore.TELEMETRY_SERVICE_UUID, OmiProtocolCore.DEVICE_TELEMETRY_UUID)?.let { bytes ->
            OmiProtocolCore.parseTelemetryUptimeSec(bytes)?.let { uptime ->
                lastUptimeSec = uptime
            }
        }

        // 2. Sync RTC UTC timestamp (19B10031)
        val nowUtc = System.currentTimeMillis() / 1000L
        writeChar(
            g,
            OmiProtocolCore.TIME_SYNC_SERVICE_UUID,
            OmiProtocolCore.TIME_SYNC_WRITE_UUID,
            OmiProtocolCore.buildRtcSyncPayload(nowUtc),
            withResponse = true,
        )

        // 3. Subscribe strictly one-by-one to Storage, Button, Battery, Charging, and Live Audio
        enableNotifications(g, OmiProtocolCore.STORAGE_SERVICE_UUID, OmiProtocolCore.STORAGE_DATA_CTRL_UUID)
        enableNotifications(g, OmiProtocolCore.BUTTON_SERVICE_UUID, OmiProtocolCore.BUTTON_TRIGGER_UUID)
        enableNotifications(g, OmiProtocolCore.BATTERY_SERVICE_UUID, OmiProtocolCore.BATTERY_LEVEL_UUID)
        enableNotifications(g, OmiProtocolCore.SETTINGS_SERVICE_UUID, OmiProtocolCore.CHARGING_STATE_UUID)
        enableNotifications(g, OmiProtocolCore.AUDIO_SERVICE_UUID, OmiProtocolCore.AUDIO_DATA_STREAM_UUID)

        // 4. Open live WebSocket to paired Citta Node (companion mode) & query Gen-3 SD NAND Ring Custody status
        if (!prefs.isStandaloneMode()) {
            openLiveWebSocket()
        }
        if (OmiProtocolCore.isRingCustodySupported(OmiRelayStateHolder.state.value.firmwareRev)) {
            queryRingInfo(g)
        }
        OmiRelayStateHolder.update {
            it.copy(
                statusNote = if (prefs.isStandaloneMode()) "Connected (On-Device)" else "Connected & streaming",
            )
        }

        val st = OmiRelayStateHolder.state.value
        if (st.ringUnreadRecords > 0L && OmiProtocolCore.isRingCustodySupported(st.firmwareRev)) {
            drainAllRingRecords()
        }
    }

    private fun handleNotification(uuid: UUID, raw: ByteArray) {
        when (uuid) {
            OmiProtocolCore.AUDIO_DATA_STREAM_UUID -> {
                val standalone = prefs.isStandaloneMode()
                if (!standalone && wsConnected && raw.size > 3) {
                    liveWs?.send(raw.toByteString())
                }
                val frame = audioAssembler.pushNotification(raw)
                if (frame != null && frame.isNotEmpty()) {
                    OmiRelayStateHolder.update { it.copy(liveFramesRelayed = it.liveFramesRelayed + 1L) }
                    if (standalone) {
                        var shouldFlush = false
                        synchronized(standaloneBufLock) {
                            standaloneOpusBuf.add(frame)
                            lastStandaloneFrameMs = System.currentTimeMillis()
                            if (standaloneOpusBuf.size >= 1000) {
                                shouldFlush = true
                            }
                        }
                        if (shouldFlush) {
                            flushStandaloneAudioBuffer("max_frames")
                        }
                    }
                }
            }

            OmiProtocolCore.STORAGE_DATA_CTRL_UUID -> {
                if (raw.isNotEmpty() && (raw[0].toInt() and 0xFF) == OmiProtocolCore.NOTIFY_INFO) {
                    OmiProtocolCore.parseRingInfo(raw)?.let { info ->
                        applyRingInfo(info)
                        sendTelemetryOverWs()
                    }
                }
                ringPackets.trySend(raw)
            }

            OmiProtocolCore.BUTTON_TRIGGER_UUID -> {
                val code = OmiProtocolCore.parseButtonEventCode(raw) ?: return
                scope.launch {
                    if (prefs.isStandaloneMode()) {
                        if (code == 1 || code == 2) {
                            flushStandaloneAudioBuffer("button_tap")
                        }
                    } else if (wsConnected) {
                        val ts = System.currentTimeMillis()
                        liveWs?.send("""{"type":"button_event","event_code":$code,"timestamp_ms":$ts}""")
                        if (code == 1 || code == 2) {
                            liveWs?.send("""{"action":"flush"}""")
                        }
                    }
                    triggerHaptic(if (code == 2) 2 else 1)
                }
            }

            OmiProtocolCore.BATTERY_LEVEL_UUID -> {
                if (raw.isNotEmpty()) {
                    val lvl = raw[0].toInt() and 0xFF
                    OmiRelayStateHolder.update { it.copy(batteryLevel = lvl) }
                    sendTelemetryOverWs()
                }
            }

            OmiProtocolCore.CHARGING_STATE_UUID -> {
                if (raw.isNotEmpty()) {
                    val chg = raw[0].toInt() == 1
                    OmiRelayStateHolder.update { it.copy(isCharging = chg) }
                    sendTelemetryOverWs()
                }
            }
        }
    }

    private fun isPhoneMediaPlaying(): Boolean = runCatching {
        getSystemService(AudioManager::class.java)?.isMusicActive == true
    }.getOrDefault(false)

    private fun sendTelemetryOverWs() {
        val ws = liveWs ?: return
        if (!wsConnected) return
        val st = OmiRelayStateHolder.state.value
        val mediaPlaying = isPhoneMediaPlaying()
        val payload = buildString {
            append("""{"type":"telemetry","ble_connected":${st.bleConnected}""")
            st.batteryLevel?.let { append(""","battery_level":$it""") }
            append(""","is_charging":${st.isCharging}""")
            st.rssi?.let { append(""","rssi":$it""") }
            if (st.firmwareRev.isNotBlank()) append(""","firmware_revision":"${st.firmwareRev}"""")
            st.ringWriteSeq?.let { append(""","ring_write_seq":$it""") }
            st.ringReadSeq?.let { append(""","ring_read_seq":$it""") }
            append(""","ring_unread_records":${st.ringUnreadRecords},"spooled_batches":${st.spooledBatches},"media_playing":$mediaPlaying}""")
        }
        ws.send(payload)
    }

    private fun applyRingInfo(info: RingInfo) {
        OmiRelayStateHolder.update {
            it.copy(
                ringId = info.ringId,
                ringWriteSeq = info.writeSeq,
                ringReadSeq = info.readSeq,
                ringUnreadRecords = info.unreadRecords,
            )
        }
    }

    private suspend fun pollBatteryChargingAndRing() {
        val g = gatt ?: return
        readChar(g, OmiProtocolCore.BATTERY_SERVICE_UUID, OmiProtocolCore.BATTERY_LEVEL_UUID)?.let { bytes ->
            if (bytes.isNotEmpty()) {
                OmiRelayStateHolder.update { it.copy(batteryLevel = bytes[0].toInt() and 0xFF) }
            }
        }
        readChar(g, OmiProtocolCore.SETTINGS_SERVICE_UUID, OmiProtocolCore.CHARGING_STATE_UUID)?.let { bytes ->
            if (bytes.isNotEmpty()) {
                OmiRelayStateHolder.update { it.copy(isCharging = bytes[0].toInt() == 1) }
            }
        }
        if (OmiProtocolCore.isRingCustodySupported(OmiRelayStateHolder.state.value.firmwareRev)) {
            queryRingInfo(g)
        }
    }

    private suspend fun queryRingInfo(g: BluetoothGatt) {
        writeChar(
            g,
            OmiProtocolCore.STORAGE_SERVICE_UUID,
            OmiProtocolCore.STORAGE_DATA_CTRL_UUID,
            OmiProtocolCore.buildRingInfoCmd(),
            withResponse = true,
        )
        delay(250)
    }

    private suspend fun triggerHaptic(pulseCode: Int): Boolean {
        val g = gatt ?: return false
        return writeChar(
            g,
            OmiProtocolCore.HAPTIC_SERVICE_UUID,
            OmiProtocolCore.HAPTIC_PLAY_UUID,
            byteArrayOf(pulseCode.coerceIn(1, 3).toByte()),
            withResponse = true,
        )
    }

    private suspend fun executeSingleRingRead(
        g: BluetoothGatt,
        startSeq: Long,
        maxPackets: Int,
    ): Triple<List<ByteArray>, Int, Int?> {
        while (ringPackets.tryReceive().isSuccess) Unit
        ringAssembler.clear()

        val readCmd = OmiProtocolCore.buildRingReadCmd(startSeq, maxPackets)
        if (!writeChar(g, OmiProtocolCore.STORAGE_SERVICE_UUID, OmiProtocolCore.STORAGE_DATA_CTRL_UUID, readCmd, true)) {
            Log.w(TAG, "CMD_RING_READ writeChar failed at seq=$startSeq")
            return Triple(emptyList(), -1, null)
        }

        val drained = mutableListOf<ByteArray>()
        var doneStatus: Int? = null
        var ackStatus = 0
        val deadline = System.currentTimeMillis() + 14_000L

        while (System.currentTimeMillis() < deadline) {
            val pkt = withTimeoutOrNull(1800) { ringPackets.receive() } ?: break
            if (pkt.isEmpty()) continue
            when (pkt[0].toInt() and 0xFF) {
                OmiProtocolCore.NOTIFY_ACK -> {
                    val ack = if (pkt.size >= 2) pkt[1].toInt() and 0xFF else 0
                    if (ack != 0) {
                        ackStatus = ack
                        break
                    }
                }

                OmiProtocolCore.NOTIFY_DATA -> {
                    drained.addAll(ringAssembler.pushNotifyData(pkt))
                }

                OmiProtocolCore.NOTIFY_DONE -> {
                    doneStatus = if (pkt.size >= 2) pkt[1].toInt() and 0xFF else 0
                    break
                }
            }
        }
        return Triple(drained, ackStatus, doneStatus)
    }

    /**
     * Drains all unread 444-byte SD NAND records in 200-record batches, committing each batch
     * durably into local WAL SQLite ([CustodySpoolStore]) BEFORE issuing `CMD_RING_ADVANCE`,
     * then flushing queued batches to the paired Citta Node (`POST /v1/audio/ring-batch`).
     *
     * Non-destructive hole recovery: when `readSeq` hits unwritten/torn sectors (`status=9`),
     * probes sequentially forward `+36` records at a time (up to 64 batches) WITHOUT advancing
     * `read_seq` until real audio records are received and spooled to SQLite first.
     */
    private suspend fun drainAllRingRecords() {
        val g = gatt ?: return
        if (ringDrainInFlight) return

        val fwCheck = OmiRelayStateHolder.state.value.firmwareRev
        if (!OmiProtocolCore.isRingCustodySupported(fwCheck)) {
            OmiRelayStateHolder.update {
                it.copy(statusNote = "SD ring custody requires FW 3.0.20+ (detected: ${fwCheck.ifBlank { "unknown" }})")
            }
            return
        }

        ringDrainInFlight = true
        val pm = getSystemService(PowerManager::class.java)
        val wakeLock = runCatching {
            pm?.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "dev.tinkeringdao.citta:sd_drain")?.apply {
                setReferenceCounted(false)
                acquire(10 * 60 * 1000L)
            }
        }.getOrNull()
        OmiRelayStateHolder.update { it.copy(ringSyncActive = true, statusNote = "Draining SD card ring...") }

        try {
            var drainedBatchesSinceFlush = 0
            for (batchIdx in 0 until 300) {
                if (gatt == null) break
                queryRingInfo(g)
                val st = OmiRelayStateHolder.state.value
                val readSeq = st.ringReadSeq ?: break
                val writeSeq = st.ringWriteSeq ?: break
                if (readSeq >= writeSeq) break

                var effectiveStartSeq = readSeq
                var (drained, ackStatus, doneStatus) = executeSingleRingRead(g, readSeq, 200)
                if (ackStatus == -1) break

                if (drained.isEmpty() && (doneStatus == 9 || ackStatus == 9)) {
                    delay(250)
                    val retryRes = executeSingleRingRead(g, readSeq, 200)
                    drained = retryRes.first
                    ackStatus = retryRes.second
                    doneStatus = retryRes.third
                }

                if (drained.isEmpty() && (doneStatus == 9 || ackStatus == 9)) {
                    var probeSeq = OmiProtocolCore.computeCorruptBatchStepOver(readSeq, writeSeq)
                    var probesTried = 0
                    while (probeSeq < writeSeq && probesTried < 64 && gatt != null) {
                        probesTried++
                        OmiRelayStateHolder.update {
                            it.copy(statusNote = "Scanning past corrupt SD sector ($probesTried)...")
                        }
                        val (pDrained, pAck, pDone) = executeSingleRingRead(g, probeSeq, 36)
                        if (pAck == -1) break
                        if (pDrained.isNotEmpty()) {
                            Log.w(
                                TAG,
                                "Recovered healthy SD audio at seq=$probeSeq after ${probeSeq - readSeq} " +
                                    "unreadable record(s) from seq=$readSeq (probes=$probesTried)",
                            )
                            effectiveStartSeq = probeSeq
                            drained = pDrained
                            ackStatus = pAck
                            doneStatus = pDone
                            break
                        }
                        if (pDone != 9 && pAck != 9 && pDone != 10 && pAck != 10 && pDone != 251 && pAck != 251) {
                            break
                        }
                        val nextProbe = OmiProtocolCore.computeCorruptBatchStepOver(probeSeq, writeSeq)
                        if (nextProbe <= probeSeq) break
                        probeSeq = nextProbe
                        delay(40)
                    }
                }

                val badAck = ackStatus == 10 || ackStatus == 251
                if (drained.isNotEmpty()) {
                    val newReadSeq = effectiveStartSeq + drained.size
                    val fw = st.firmwareRev
                    val ringId = st.ringId
                    val b64Encoder = Base64.getEncoder()
                    // 1. Custodial Durability: persist raw 444B batch to SQLite FIRST
                    spoolStore.enqueueBatch(
                        deviceId = st.deviceMac.ifBlank { "omi-cv1" },
                        ringId = ringId,
                        startSeq = effectiveStartSeq,
                        endSeq = newReadSeq,
                        firmwareRevision = fw,
                        connectUtc = System.currentTimeMillis() / 1000L,
                        uptimeSec = lastUptimeSec,
                        recordsB64 = drained.map { b64Encoder.encodeToString(it) },
                    )
                    // 2. Advance pendant read_seq strictly AFTER durable SQLite commit (and FW >= 3.0.20 gate)
                    val advCmd = OmiProtocolCore.buildRingAdvanceCmd(fw, ringId, newReadSeq)
                    if (advCmd != null) {
                        writeChar(g, OmiProtocolCore.STORAGE_SERVICE_UUID, OmiProtocolCore.STORAGE_DATA_CTRL_UUID, advCmd, true)
                    }
                    drainedBatchesSinceFlush++
                    val remaining = (writeSeq - newReadSeq).coerceAtLeast(0L)
                    OmiRelayStateHolder.update {
                        it.copy(
                            ringReadSeq = newReadSeq,
                            ringUnreadRecords = remaining,
                            ringSyncedTotal = it.ringSyncedTotal + drained.size,
                            spooledBatches = spoolStore.countPending(),
                            statusNote = "Draining SD ($remaining left)",
                        )
                    }
                    if (drainedBatchesSinceFlush >= 5) {
                        drainedBatchesSinceFlush = 0
                        if (prefs.isStandaloneMode()) {
                            flushSpooledBatchesStandalone()
                            OmiRelayStateHolder.update { it.copy(spooledBatches = spoolStore.countPending()) }
                        } else {
                            val token = prefs.readDeviceToken().orEmpty()
                            if (token.isNotBlank()) {
                                flushAllSpooledBatches(prefs.lanUrl(), prefs.tailscaleUrl(), token)
                                OmiRelayStateHolder.update { it.copy(spooledBatches = spoolStore.countPending()) }
                            }
                        }
                    }
                } else if (badAck || doneStatus == 10 || doneStatus == 251) {
                    // Step over exactly one corrupt 36-record SD sector batch
                    val skipSeq = OmiProtocolCore.computeCorruptBatchStepOver(readSeq, writeSeq)
                    val advCmd = OmiProtocolCore.buildRingAdvanceCmd(st.firmwareRev, st.ringId, skipSeq)
                    if (advCmd != null) {
                        writeChar(g, OmiProtocolCore.STORAGE_SERVICE_UUID, OmiProtocolCore.STORAGE_DATA_CTRL_UUID, advCmd, true)
                    }
                    OmiRelayStateHolder.update {
                        it.copy(
                            ringReadSeq = skipSeq,
                            ringUnreadRecords = (writeSeq - skipSeq).coerceAtLeast(0L),
                        )
                    }
                } else {
                    break
                }
                delay(60)
            }

            if (prefs.isStandaloneMode()) {
                val processed = flushSpooledBatchesStandalone()
                val pending = spoolStore.countPending()
                OmiRelayStateHolder.update {
                    it.copy(
                        spooledBatches = pending,
                        statusNote = when {
                            processed > 0 -> "Transcribed $processed SD batch(es) on-device"
                            pending > 0 -> "Saved $pending SD batch(es) locally — install an ASR model in Models tab"
                            else -> "SD ring caught up (On-Device)"
                        },
                    )
                }
            } else {
                val token = prefs.readDeviceToken().orEmpty()
                val uploaded = if (token.isNotBlank()) {
                    flushAllSpooledBatches(prefs.lanUrl(), prefs.tailscaleUrl(), token)
                } else {
                    0
                }
                val pending = spoolStore.countPending()
                OmiRelayStateHolder.update {
                    it.copy(
                        spooledBatches = pending,
                        statusNote = when {
                            uploaded > 0 -> "Synced $uploaded SD batch(es) to Citta Node"
                            pending > 0 -> "Saved $pending SD batch(es) locally until node reachable"
                            else -> "SD ring caught up"
                        },
                    )
                }
            }
        } finally {
            runCatching { if (wakeLock?.isHeld == true) wakeLock.release() }
            ringDrainInFlight = false
            OmiRelayStateHolder.update { it.copy(ringSyncActive = false) }
        }
    }

    private fun flushStandaloneAudioBuffer(reason: String) {
        val frames: List<ByteArray> = synchronized(standaloneBufLock) {
            if (standaloneOpusBuf.isEmpty()) return
            val copy = ArrayList(standaloneOpusBuf)
            standaloneOpusBuf.clear()
            lastStandaloneFrameMs = 0L
            copy
        }
        scope.launch {
            val ep = standaloneCoordinator.ingestOpusFrames(
                opusFrames = frames,
                source = "omi_ble_standalone",
            )
            if (ep != null) {
                OmiRelayStateHolder.update {
                    it.copy(statusNote = "Saved on-device utterance ($reason)")
                }
            }
        }
    }

    private suspend fun flushSpooledBatchesStandalone(): Int {
        var processed = 0
        while (true) {
            val pending = spoolStore.listPending(limit = 5)
            if (pending.isEmpty()) break
            var anyProcessed = false
            for (batch in pending) {
                val ok = standaloneCoordinator.processSpooledRingBatch(batch)
                if (ok) {
                    spoolStore.deleteBatch(batch.spoolId)
                    processed++
                    anyProcessed = true
                } else {
                    // ASR model unavailable or decode failed — preserve raw audio safely in SQLite spool
                    return processed
                }
            }
            if (!anyProcessed) break
        }
        return processed
    }

    private suspend fun flushAllSpooledBatches(
        lanUrl: String,
        tailscaleUrl: String,
        token: String,
    ): Int {
        if (token.isBlank()) return 0
        var uploaded = 0
        while (true) {
            val pending = spoolStore.listPending(limit = 5)
            if (pending.isEmpty()) break
            var anySuccess = false
            for (batch in pending) {
                val ackedBase = repo.uploadRingBatch(lanUrl, tailscaleUrl, token, batch)
                if (ackedBase != null) {
                    spoolStore.deleteBatch(batch.spoolId)
                    uploaded++
                    anySuccess = true
                } else {
                    return uploaded
                }
            }
            if (!anySuccess) break
        }
        return uploaded
    }

    private suspend fun openLiveWebSocket() {
        val token = prefs.readDeviceToken().orEmpty()
        if (token.isBlank() || wsConnecting) return
        wsConnecting = true
        runCatching { liveWs?.close(1000, "Reopening") }
        val opened = repo.openAudioStreamWebSocket(
            lanUrl = prefs.lanUrl(),
            tailscaleUrl = prefs.tailscaleUrl(),
            token = token,
            listener = object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    wsConnecting = false
                    wsConnected = true
                    Log.i(TAG, "Live audio WebSocket open")
                    sendTelemetryOverWs()
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    wsConnecting = false
                    wsConnected = false
                    Log.w(TAG, "Live audio WebSocket failed: code=${response?.code} err=${t.message}")
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    wsConnecting = false
                    wsConnected = false
                }
            },
        )
        if (opened == null) {
            wsConnecting = false
            wsConnected = false
            liveWs = null
        } else {
            liveWs = opened.second
        }
    }

    private suspend fun enableNotifications(g: BluetoothGatt, svcUuid: UUID, charUuid: UUID): Boolean =
        gattMutex.withLock {
            val ch = g.getService(svcUuid)?.getCharacteristic(charUuid) ?: return@withLock false
            g.setCharacteristicNotification(ch, true)
            val cccd = ch.getDescriptor(OmiProtocolCore.CCCD_UUID) ?: return@withLock true
            val deferred = CompletableDeferred<Boolean>()
            pendingGattOp = deferred
            val ok = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                g.writeDescriptor(cccd, BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE) == BluetoothGatt.GATT_SUCCESS
            } else {
                @Suppress("DEPRECATION")
                cccd.value = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
                @Suppress("DEPRECATION")
                g.writeDescriptor(cccd)
            }
            if (!ok) {
                pendingGattOp = null
                return@withLock false
            }
            withTimeoutOrNull(3000) { deferred.await() } ?: false
        }

    private suspend fun writeChar(
        g: BluetoothGatt,
        svcUuid: UUID,
        charUuid: UUID,
        payload: ByteArray,
        withResponse: Boolean,
    ): Boolean = gattMutex.withLock {
        val ch = g.getService(svcUuid)?.getCharacteristic(charUuid) ?: return@withLock false
        val writeType = if (withResponse) {
            BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
        } else {
            BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
        }
        val deferred = CompletableDeferred<Boolean>()
        pendingGattOp = deferred
        val started = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            g.writeCharacteristic(ch, payload, writeType) == BluetoothGatt.GATT_SUCCESS
        } else {
            @Suppress("DEPRECATION")
            ch.writeType = writeType
            @Suppress("DEPRECATION")
            ch.value = payload
            @Suppress("DEPRECATION")
            g.writeCharacteristic(ch)
        }
        if (!started) {
            pendingGattOp = null
            return@withLock false
        }
        withTimeoutOrNull(3000) { deferred.await() } ?: false
    }

    private suspend fun readChar(g: BluetoothGatt, svcUuid: UUID, charUuid: UUID): ByteArray? =
        gattMutex.withLock {
            val ch = g.getService(svcUuid)?.getCharacteristic(charUuid) ?: return@withLock null
            val deferred = CompletableDeferred<ByteArray?>()
            pendingReadValue = deferred
            if (!g.readCharacteristic(ch)) {
                pendingReadValue = null
                return@withLock null
            }
            withTimeoutOrNull(2500) { deferred.await() }
        }
}
