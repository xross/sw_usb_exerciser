#include <platform.h>
#include "xuh.h"

void midi(chanend c_out[2], chanend c_in[2]);

int main(void)
{
    chan c_out[2], c_in[2];
    par
    {
        on tile[0]: XUH_Manager(c_out, 2, c_in, 2);
        on tile[0]: midi(c_out, c_in);
    }
    return 0;
}
