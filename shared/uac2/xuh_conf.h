#ifndef XUH_CONF_H_
#define XUH_CONF_H_

/* Include the zero-bandwidth settings and the class-specific descriptors. */
#define XUH_MAX_INTERFACES 12
#if defined(UAC2_CHANNELS) && UAC2_CHANNELS > 8
#define XUH_CONFIG_DESC_MAX 2048
#else
#define XUH_CONFIG_DESC_MAX 1024
#endif

#endif
