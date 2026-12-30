package io.sortmyplate

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import io.sortmyplate.network.AndroidOAuthHolder
import io.sortmyplate.network.OAuthDeepLinkBus
import io.sortmyplate.platform.AndroidPdfPickerHolder

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        AndroidOAuthHolder.appContext = applicationContext
        AndroidOAuthHolder.setActivity(this)
        AndroidPdfPickerHolder.register(this)
        intent?.dataString?.let { OAuthDeepLinkBus.emitUri(it) }
        enableEdgeToEdge()
        setContent {
            App()
        }
    }

    override fun onResume() {
        super.onResume()
        AndroidOAuthHolder.setActivity(this)
        AndroidPdfPickerHolder.setActivity(this)
    }

    override fun onDestroy() {
        AndroidPdfPickerHolder.unregister(this)
        super.onDestroy()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        intent.dataString?.let { OAuthDeepLinkBus.emitUri(it) }
    }
}
